"""Passwords, sessions, role guards and CSRF checks."""

import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from casebook.db import get_db
from casebook.models import ROLE_ADMIN, ROLE_STUDENT, User, utcnow

_hasher = PasswordHasher()
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class AuthRedirect(Exception):
    """Raised by guards. The app turns it into a redirect (or HX-Redirect)."""

    def __init__(self, url: str) -> None:
        self.url = url


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def new_password() -> str:
    return secrets.token_urlsafe(9)


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


def login_user(request: Request, db: Session, user: User) -> None:
    request.session.clear()
    request.session["uid"] = user.id
    request.session["csrf"] = secrets.token_urlsafe(32)
    user.last_login_at = utcnow()
    db.commit()


def logout_user(request: Request) -> None:
    request.session.clear()


def home_url(user: User | None) -> str:
    if user is None:
        return "/login"
    return "/admin" if user.role == ROLE_ADMIN else "/student"


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    uid = request.session.get("uid")
    user = db.get(User, uid) if uid else None
    if user is not None and not user.active:
        user = None
    request.state.user = user
    return user


async def verify_csrf(request: Request) -> None:
    if request.method not in UNSAFE_METHODS:
        return
    sent = request.headers.get("x-csrf-token")
    if not sent:
        ctype = request.headers.get("content-type", "")
        if ctype.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
            form = await request.form()
            sent = form.get("csrf_token")
    if not csrf_matches(request, sent):
        raise HTTPException(status_code=403, detail="Your session expired. Reload the page and try again.")


def csrf_matches(request: Request, sent: str | None) -> bool:
    expected = request.session.get("csrf", "")
    return bool(expected) and secrets.compare_digest(str(sent or ""), expected)


def require_user(user: User | None = Depends(get_current_user)) -> User:
    if user is None:
        raise AuthRedirect("/login")
    return user


def require_admin(user: User = Depends(require_user)) -> User:
    if user.role != ROLE_ADMIN:
        raise AuthRedirect(home_url(user))
    return user


def require_student(user: User = Depends(require_user)) -> User:
    if user.role != ROLE_STUDENT:
        raise AuthRedirect(home_url(user))
    return user
