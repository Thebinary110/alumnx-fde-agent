"""Database engine and session. SQLite for local work, PostgreSQL in production, same models."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def _normalise(url: str) -> str:
    """Hosting providers hand out postgres:// URLs; SQLAlchemy's async driver wants postgresql+asyncpg://."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+asyncpg://" + url[len(prefix) :]
    # asyncpg does not understand libpq's sslmode/channel_binding query parameters.
    if url.startswith("postgresql+asyncpg://") and "?" in url:
        base, query = url.split("?", 1)
        keep = [p for p in query.split("&") if not p.startswith(("sslmode=", "channel_binding="))]
        needs_ssl = "sslmode=require" in query or "sslmode=verify" in query
        if needs_ssl:
            keep.append("ssl=require")
        url = base + ("?" + "&".join(keep) if keep else "")
    return url


engine = create_async_engine(_normalise(get_settings().database_url), pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def create_tables() -> None:
    from app import models  # noqa: F401  (registers the tables)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
