"""Shared request dependencies: database session, current user and candidate access."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from leo.config import get_settings
from leo.db import get_session
from leo.models import Candidate, CandidateMembership, User
from leo.security import read_token

SessionDep = Annotated[Session, Depends(get_session)]


def current_user(
    session: SessionDep,
    authorization: Annotated[str | None, Header()] = None,
    leo_session: Annotated[str | None, Cookie()] = None,
) -> User:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif leo_session:
        token = leo_session
    user_id = read_token(token, get_settings().secret_key) if token else None
    user = None
    if user_id:
        try:
            user = session.get(User, uuid.UUID(user_id))
        except ValueError:
            user = None
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


UserDep = Annotated[User, Depends(current_user)]


def accessible_candidates(session: Session, user: User) -> list[Candidate]:
    return list(
        session.scalars(
            select(Candidate)
            .join(CandidateMembership, CandidateMembership.candidate_id == Candidate.id)
            .where(CandidateMembership.user_id == user.id)
            .order_by(Candidate.slug)
        )
    )


def authorized_candidate(session: Session, user: User, candidate_id: uuid.UUID) -> Candidate:
    """Return the candidate only if the user is a member. Otherwise 404, never 403,
    so that candidate ids cannot be probed."""
    candidate = session.scalar(
        select(Candidate)
        .join(CandidateMembership, CandidateMembership.candidate_id == Candidate.id)
        .where(CandidateMembership.user_id == user.id, Candidate.id == candidate_id)
    )
    if candidate is None:
        raise HTTPException(status_code=404, detail="Candidate not found")
    return candidate


def require_admin(user: UserDep) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Administrator access required")
    return user


AdminDep = Annotated[User, Depends(require_admin)]
