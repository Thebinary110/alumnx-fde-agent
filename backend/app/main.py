from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from app.api import admin, auth, chat
from app.chat import drain_background
from app.config import REPO_ROOT, get_settings
from app.db import SessionLocal, create_tables
from app.kb.store import get_kb, load_kb
from app.llm import get_llm
from app.models import User
from app.security import hash_password

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")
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
    await create_tables()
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


app = FastAPI(
    title="Alumnx AI Labs assistant", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json"
)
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
