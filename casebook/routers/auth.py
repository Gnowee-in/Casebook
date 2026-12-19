"""Sign in and sign out."""

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casebook.auth import (
    csrf_matches,
    get_current_user,
    hash_password,
    home_url,
    login_user,
    logout_user,
    verify_csrf,
    verify_password,
)
from casebook.db import get_db
from casebook.models import ROLE_ADMIN, User
from casebook.web import redirect, render

router = APIRouter()


@router.get("/")
def index(request: Request, user: User | None = Depends(get_current_user)):
    return redirect(request, home_url(user))


@router.get("/login")
def login_page(request: Request, role: str = "student", user: User | None = Depends(get_current_user)):
    if user is not None:
        return redirect(request, home_url(user))
    return render(request, "auth/login.html", {"role": "admin" if role == "admin" else "student"})


@router.post("/login")
def login(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    role: str = Form("student"),
    csrf_token: str = Form(""),
    db: Session = Depends(get_db),
):
    role = "admin" if role == "admin" else "student"
    if not csrf_matches(request, csrf_token):
        # A login page left open across a restart or a sign-in in another tab
        # has a stale token. Show the form again with a fresh one instead of a
        # 403 page; nothing is lost but one click.
        request.session.pop("csrf", None)
        return render(request, "auth/login.html", {
            "role": role, "email": email,
            "error": "This page was out of date, so you weren't signed in. Sign in again.",
        })
    user = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    error = None
    if user is None or not user.active or not verify_password(user.password_hash, password):
        error = "That email and password don't match an account."
    elif (user.role == ROLE_ADMIN) != (role == "admin"):
        other = "Admin" if user.role == ROLE_ADMIN else "Student"
        article = "an" if other == "Admin" else "a"
        error = f"This is {article} {other.lower()} account. Switch to {other} to sign in."
    if error:
        return render(
            request,
            "auth/login.html",
            {"role": role, "email": email, "error": error},
            status_code=400,
        )
    login_user(request, db, user)
    return redirect(request, home_url(user), full=True)


@router.post("/logout", dependencies=[Depends(verify_csrf)])
def logout(request: Request):
    logout_user(request)
    return redirect(request, "/login", full=True)


def _invited(db: Session, token: str) -> User | None:
    from casebook.services.mail import read_invite

    data = read_invite(token)
    if not data:
        return None
    user = db.get(User, data.get("uid"))
    if user is None or not user.active or user.password_hash[-12:] != data.get("h"):
        return None
    return user


@router.get("/invite/{token}")
def invite_page(request: Request, token: str, db: Session = Depends(get_db)):
    user = _invited(db, token)
    return render(request, "auth/invite.html", {"invitee": user, "token": token},
                  status_code=200 if user else 410)


@router.post("/invite/{token}", dependencies=[Depends(verify_csrf)])
def invite_set_password(request: Request, token: str, password: str = Form(""), confirm: str = Form(""),
                        db: Session = Depends(get_db)):
    user = _invited(db, token)
    if user is None:
        return render(request, "auth/invite.html", {"invitee": None, "token": token}, status_code=410)
    error = None
    if len(password) < 8:
        error = "Use at least 8 characters."
    elif password != confirm:
        error = "The two passwords don't match."
    if error:
        return render(request, "auth/invite.html", {"invitee": user, "token": token, "error": error}, status_code=400)
    user.password_hash = hash_password(password)
    login_user(request, db, user)
    return redirect(request, home_url(user), toast=f"Welcome, {user.name.split(' ')[0]}. Your password is set.", full=True)
