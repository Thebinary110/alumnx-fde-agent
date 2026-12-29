"""Sign-in: hashed passwords and a signed session cookie that scripts in the page cannot read."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Cookie, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session
from app.models import User

COOKIE = "alumnx_session"
_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def set_session_cookie(response: Response, user: User) -> None:
    settings = get_settings()
    expires = datetime.now(UTC) + timedelta(hours=settings.session_hours)
    token = jwt.encode(
        {"sub": user.id, "exp": expires}, settings.secret_key.get_secret_value(), algorithm="HS256"
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings.session_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "production",
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/")


async def current_user(
    token: str | None = Cookie(default=None, alias=COOKIE), session: AsyncSession = Depends(get_session)
) -> User:
    unauthorised = HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    if not token:
        raise unauthorised
    try:
        payload = jwt.decode(token, get_settings().secret_key.get_secret_value(), algorithms=["HS256"])
    except jwt.PyJWTError:
        raise unauthorised from None
    user = await session.get(User, payload.get("sub", ""))
    if user is None:
        raise unauthorised
    return user


async def admin_user(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This page is for the Alumnx team.")
    return user
