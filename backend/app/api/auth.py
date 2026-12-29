from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.serializers import user_out
from app.db import get_session
from app.models import ResumeProfile, User
from app.security import (
    clear_session_cookie,
    current_user,
    hash_password,
    set_session_cookie,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class SignUp(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class SignIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


async def _has_resume(session: AsyncSession, user_id: str) -> bool:
    return (
        await session.execute(select(ResumeProfile.id).where(ResumeProfile.user_id == user_id))
    ).first() is not None


@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def signup(body: SignUp, response: Response, session: AsyncSession = Depends(get_session)):
    email = body.email.lower()
    if (await session.execute(select(User.id).where(User.email == email))).first():
        raise HTTPException(
            status.HTTP_409_CONFLICT, "An account with this email already exists. Please sign in."
        )
    user = User(email=email, name=body.name.strip(), password_hash=hash_password(body.password))
    session.add(user)
    await session.commit()
    set_session_cookie(response, user)
    return user_out(user)


@router.post("/login")
async def login(body: SignIn, response: Response, session: AsyncSession = Depends(get_session)):
    user = (await session.execute(select(User).where(User.email == body.email.lower()))).scalars().first()
    # Same message for an unknown email and a wrong password, so the form does not reveal who has an account.
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email or password is incorrect.")
    set_session_cookie(response, user)
    return user_out(user, await _has_resume(session, user.id))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response):
    clear_session_cookie(response)


@router.get("/me")
async def me(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    return user_out(user, await _has_resume(session, user.id))
