"""Students roster: search, add one, import a CSV, resend invites."""

import csv
import io
from collections import Counter

from email_validator import EmailNotValidError, validate_email
from fastapi import Depends, File, HTTPException, Request, UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from casebook.auth import hash_password, new_password
from casebook.db import get_db
from casebook.models import ROLE_STUDENT, Activity, Submission, User
from casebook.routers.deps import admin_router
from casebook.services import progress
from casebook.services.course import current_course
from casebook.services.mail import send_invite
from casebook.services.student import visible_days, visible_subjects
from casebook.web import render

router = admin_router()
PAGE_SIZE = 10
DEFAULT_BATCH = "2026 batch"


def _open_days(db: Session) -> int:
    course = current_course(db)
    return sum(len(visible_days(s, course)) for s in visible_subjects(db, course))


def _batches(db: Session) -> list[str]:
    found = [b for (b,) in db.execute(select(User.batch).where(User.role == ROLE_STUDENT).distinct()) if b]
    return sorted(set(found) | {DEFAULT_BATCH}, reverse=True)


def _context(db: Session, q: str = "", page: int = 1) -> dict:
    query = select(User).where(User.role == ROLE_STUDENT)
    q = q.strip()
    if q:
        like = f"%{q.lower()}%"
        query = query.where(or_(func.lower(User.name).like(like), func.lower(User.email).like(like)))
    students = db.scalars(query.order_by(User.name)).all()
    total = len(students)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, min(page, pages))
    shown = students[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    stats = {}
    for s in shown:
        subs = db.scalars(select(Submission).where(Submission.student_id == s.id)
                          .order_by(Submission.submitted_at.desc())).all()
        done = [x.final_total for x in subs if x.final_total is not None]
        stats[s.id] = {"count": len(subs), "avg": sum(done) / len(done) if done else None,
                       "last": subs[0] if subs else None}
    all_count = db.scalar(select(func.count()).select_from(User).where(User.role == ROLE_STUDENT)) or 0
    batches = Counter(b for (b,) in db.execute(select(User.batch).where(User.role == ROLE_STUDENT)) if b)
    return {"students": shown, "stats": stats, "q": q, "page": page, "pages": pages, "total": total,
            "all_count": all_count, "open_days": _open_days(db), "batches": _batches(db),
            "main_batch": batches.most_common(1)[0][0] if batches else DEFAULT_BATCH,
            "start": (page - 1) * PAGE_SIZE}


@router.get("/students")
def students(request: Request, q: str = "", page: int = 1, db: Session = Depends(get_db)):
    return render(request, "admin/students.html", _context(db, q, page))


def _clean_email(raw: str) -> str:
    raw = raw.strip()
    try:
        return validate_email(raw, check_deliverability=False).normalized.lower()
    except EmailNotValidError as exc:
        # Accept internal school domains such as name@campus.local, which the
        # validator rejects as special-use. Check the rest of the address.
        local, _, domain = raw.rpartition("@")
        if "special-use" not in str(exc) or not domain or "." not in domain:
            raise
        validate_email(f"{local}@example.com", check_deliverability=False)
        return raw.lower()


def _add(db: Session, name: str, email: str, batch: str) -> User:
    user = User(role=ROLE_STUDENT, name=name.strip(), email=email, batch=batch.strip() or DEFAULT_BATCH,
                password_hash=hash_password(new_password()))
    db.add(user)
    db.flush()
    return user


@router.post("/students")
async def add_student(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    name, raw_email, batch = (form.get("name") or "").strip(), form.get("email") or "", form.get("batch") or ""
    errors = {}
    email = ""
    if not name:
        errors["name"] = "Enter the student’s full name."
    try:
        email = _clean_email(raw_email)
    except EmailNotValidError:
        errors["email"] = "Enter a valid email, like name@yourschool.edu."
    if email and db.scalar(select(User).where(func.lower(User.email) == email)):
        errors["email"] = "There’s already an account with this email."
    if errors:
        ctx = _context(db)
        ctx.update(errors=errors, form={"name": name, "email": raw_email, "batch": batch})
        return render(request, "admin/students.html", ctx)
    user = _add(db, name, email, batch)
    result = send_invite(user)
    db.add(Activity(actor="You", text=f"Added {user.name} to {user.batch}", kind="students", link="/admin/students"))
    db.commit()
    ctx = _context(db)
    ctx["invites"] = [{"name": user.name, "email": user.email, "link": result.link, "sent": result.sent,
                       "error": result.error}]
    toast = f"Invite sent to {user.email}." if result.sent else f"Added {user.name}."
    return render(request, "admin/students.html", ctx, toast=toast)


@router.post("/students/{user_id}/invite")
def resend_invite(request: Request, user_id: int, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None or user.role != ROLE_STUDENT:
        raise HTTPException(404, "That student doesn't exist.")
    result = send_invite(user)
    db.commit()
    return render(request, "admin/dialogs/invite_link.html", {"invites": [
        {"name": user.name, "email": user.email, "link": result.link, "sent": result.sent, "error": result.error}]})


@router.get("/students/import")
def import_dialog(request: Request):
    return render(request, "admin/dialogs/import_students.html", {})


def parse_csv(text: str) -> tuple[list[dict], list[str]]:
    """Rows of name,email[,batch]. A header row is optional."""
    rows, problems = [], []
    reader = csv.reader(io.StringIO(text))
    for i, cols in enumerate(reader, start=1):
        cols = [c.strip() for c in cols]
        if not any(cols):
            continue
        if i == 1 and cols[0].lower() in ("name", "full name"):
            continue
        if len(cols) < 2:
            problems.append(f"Row {i}: needs a name and an email.")
            continue
        rows.append({"row": i, "name": cols[0], "email": cols[1], "batch": cols[2] if len(cols) > 2 else ""})
    return rows, problems


@router.post("/students/import")
async def import_students(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db)):
    raw = await file.read(1_000_000)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    rows, problems = parse_csv(text)
    added, invites = [], []
    seen: set[str] = set()
    for r in rows:
        try:
            email = _clean_email(r["email"])
        except EmailNotValidError:
            problems.append(f"Row {r['row']}: “{r['email']}” isn’t a valid email.")
            continue
        if not r["name"]:
            problems.append(f"Row {r['row']}: no name.")
            continue
        if email in seen or db.scalar(select(User).where(func.lower(User.email) == email)):
            problems.append(f"Row {r['row']}: {email} already has an account.")
            continue
        seen.add(email)
        user = _add(db, r["name"], email, r["batch"])
        res = send_invite(user)
        added.append(user)
        invites.append({"name": user.name, "email": user.email, "link": res.link, "sent": res.sent, "error": res.error})
    if added:
        db.add(Activity(actor="You", text=f"Imported {len(added)} student{'s' if len(added) != 1 else ''}",
                        kind="students", link="/admin/students"))
    db.commit()
    ctx = _context(db)
    ctx.update(invites=invites, problems=problems, imported=len(added))
    return render(request, "admin/students.html", ctx,
                  toast=f"Added {len(added)} student{'s' if len(added) != 1 else ''}." if added else None)


@router.get("/students/{user_id}")
def student_detail(request: Request, user_id: int, db: Session = Depends(get_db)):
    student = db.get(User, user_id)
    if student is None or student.role != ROLE_STUDENT:
        raise HTTPException(404, "No such student.")
    scores = progress.student_scores(db, student.id)
    ranking = progress.class_ranking(db)
    mine = progress.average(scores)
    rank = next((i for i, r in enumerate(ranking, start=1) if r.user.id == student.id and r.avg is not None), None)
    return render(request, "admin/student.html", {
        "student": student, "scores": scores, "avg": mine, "class_avg": progress.class_average(ranking),
        "rank": rank, "ranked": sum(1 for r in ranking if r.avg is not None),
        "waiting": sum(1 for s in scores if not s.confirmed and s.value is not None),
        "marking": sum(1 for s in scores if s.value is None and not s.confirmed),
        "criteria": progress.criterion_shares(scores), "open_days": _open_days(db),
    })
