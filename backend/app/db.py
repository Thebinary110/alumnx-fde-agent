"""Database engine and session. SQLite for local work, PostgreSQL in production, same models."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import event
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


def _engine_options(url: str) -> dict:
    options: dict = {"pool_pre_ping": True}
    if url.startswith("postgresql"):
        settings = get_settings()
        # Connections are held only for short reads and writes, never across a model call, so a small pool
        # serves many concurrent turns. Keep (pool + overflow) x app instances under the database's limit.
        options.update(
            pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow, pool_recycle=1800
        )
    return options


_url = _normalise(get_settings().database_url)
engine = create_async_engine(_url, **_engine_options(_url))

if _url.startswith("sqlite"):

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragmas(connection, _record) -> None:
        """SQLite allows one writer at a time. These settings make concurrent requests wait their turn
        instead of failing with "database is locked", and switch on the foreign-key rules PostgreSQL enforces."""
        cursor = connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=20000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def create_tables() -> None:
    from app import models  # noqa: F401  (registers the tables)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
