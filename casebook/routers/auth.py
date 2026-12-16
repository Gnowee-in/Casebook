"""Sign in and sign out."""

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casebook.auth import (
    get_current_user,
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


@router.post("/login", dependencies=[Depends(verify_csrf)])
def login(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    role: str = Form("student"),
    db: Session = Depends(get_db),
):
    role = "admin" if role == "admin" else "student"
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
    return redirect(request, home_url(user))


@router.post("/logout", dependencies=[Depends(verify_csrf)])
def logout(request: Request):
    logout_user(request)
    return redirect(request, "/login")
