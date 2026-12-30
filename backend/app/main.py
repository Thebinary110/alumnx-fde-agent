from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from app import tracestore, tracing
from app.api import admin, auth, chat, observe
from app.chat import drain_background
from app.config import REPO_ROOT, get_settings
from app.db import SessionLocal, create_tables
from app.kb.store import get_kb, load_kb
from app.llm import get_llm
from app.logsafe import protect_logs
from app.models import User
from app.otlp import get_exporter
from app.reqlog import RequestLog, log_turn, setup_logging
from app.security import hash_password

setup_logging(get_settings().log_format)
log = logging.getLogger("app")


def _secrets() -> list[str]:
    settings = get_settings()
    held = (
        settings.gemini_api_key,
        settings.alumnx_mcp_url,
        settings.secret_key,
        settings.admin_password,
        settings.demo_password,
        settings.langfuse_secret_key,
        settings.langfuse_public_key,
        settings.otel_exporter_otlp_headers,
    )
    return [s.get_secret_value() for s in held if s is not None]


protect_logs(_secrets())  # before anything can make a request
FRONTEND = REPO_ROOT / "frontend" / "dist"


async def _seed_accounts() -> None:
    settings = get_settings()
    wanted = [
        (settings.admin_email, settings.admin_password, "Alumnx team", "admin"),
        (settings.demo_email, settings.demo_password, "Demo learner", "user"),
    ]
    async with SessionLocal() as session:
        for email, password, name, role in wanted:
            if not email or password is None:
                continue
            existing = (
                (await session.execute(select(User).where(User.email == email.lower()))).scalars().first()
            )
            if existing is None:
                session.add(
                    User(
                        email=email.lower(),
                        name=name,
                        role=role,
                        password_hash=hash_password(password.get_secret_value()),
                    )
                )
            elif existing.role != role:
                existing.role = role
        await session.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    protect_logs(_secrets())  # again, now that the server has added its own log handlers
    await create_tables()
    # Where finished spans go: this app's database, a log line per turn, and an outside tool if one is set.
    exporter = get_exporter()
    tracing.add_sink("database", tracestore.save)
    tracing.add_sink("log", log_turn)
    if exporter.enabled:
        tracing.add_sink("export", exporter.sink)
        await exporter.start()
    await tracestore.prune()
    async with SessionLocal() as session:
        kb = await load_kb(session, get_llm())
    await _seed_accounts()
    log.info(
        "ready: %d Knowledge Base sections (%s), model=%s, jobs portal %s",
        len(kb.sections),
        "vectors" if kb.index.has_vectors else "keywords only",
        type(get_llm()).__name__,
        "connected" if settings.alumnx_mcp_url else "not configured",
    )
    yield
    await drain_background()
    await exporter.stop()


# Everything the page needs comes from this origin, so the policy can forbid the rest. If a reply or a job
# posting ever carried markup, the browser would still refuse to run it or to send data elsewhere.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
    "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)


class SecurityHeaders:
    """Adds browser protections to every response. Plain ASGI, so streamed replies pass through untouched."""

    def __init__(self, inner, production: bool) -> None:
        self.inner = inner
        self.common = [
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"referrer-policy", b"no-referrer"),
            (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
            (b"content-security-policy", CONTENT_SECURITY_POLICY.encode()),
        ]
        if production:
            self.common.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        path = scope.get("path", "")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers += [h for h in self.common if h[0] not in present]
                if b"cache-control" not in present:
                    if path.startswith("/api/"):
                        cache = b"no-store"  # personal data: never kept by a browser or a proxy
                    elif path.startswith("/assets/"):
                        cache = b"public, max-age=31536000, immutable"  # file names carry a content hash
                    else:
                        cache = b"no-cache"
                    headers.append((b"cache-control", cache))
                message = {**message, "headers": headers}
            await send(message)

        await self.inner(scope, receive, send_with_headers)


_production = get_settings().app_env == "production"
app = FastAPI(
    title="Alumnx AI Labs assistant",
    lifespan=lifespan,
    # The interactive API pages load scripts from a CDN and describe every endpoint; development only.
    docs_url=None if _production else "/api/docs",
    redoc_url=None,
    openapi_url=None if _production else "/api/openapi.json",
)
app.add_middleware(SecurityHeaders, production=_production)
app.add_middleware(RequestLog)
if get_settings().cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
app.include_router(auth.router)
app.include_router(chat.router)
app.include_router(admin.router)
app.include_router(observe.router)


@app.get("/api/health")
async def health():
    settings = get_settings()
    kb = get_kb()
    return {
        "status": "ok",
        "model": "configured" if settings.gemini_api_key else "stand-in (no key)",
        "jobs_portal": "configured" if settings.alumnx_mcp_url else "not configured",
        "kb_sections": len(kb.sections),
        "kb_mode": settings.kb_mode,
        "tracing": settings.trace_mode,
        "trace_export": [d.name for d in get_exporter().destinations] or "off",
    }


if FRONTEND.is_dir():
    app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        candidate = (FRONTEND / path).resolve()
        if path and candidate.is_file() and FRONTEND.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(Path(FRONTEND / "index.html"))
