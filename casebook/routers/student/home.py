"""Student home: today's topic, choose a subject and topic, pick a case."""

from datetime import datetime

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from casebook.auth import require_student
from casebook.db import get_db
from casebook.models import User
from casebook.routers.deps import student_router
from casebook.services.course import current_course
from casebook.services.day_types import label as day_type_label
from casebook.services.student import shared_cases, subject_progress, submissions_by_day, visible_days, visible_subjects
from casebook.web import render

router = student_router()


def greeting(now: datetime) -> str:
    if now.hour < 12:
        return "Good morning"
    if now.hour < 17:
        return "Good afternoon"
    return "Good evening"


def day_chip(day, today, subs: list) -> tuple[str, str] | None:
    if subs:
        if any(s.status != "confirmed" for s in subs):
            return ("Marking", "badge-amber")
        return (f"{len(subs)} done", "badge-green")
    if today is not None and day.id == today.id:
        return ("Today", "badge-dark")
    return None


@router.get("")
def home(request: Request, subject: str | None = None, day: int | None = None, db: Session = Depends(get_db)):
    user: User = request.state.user
    course = current_course(db)
    today = course.current_day
    subjects = visible_subjects(db, course)
    now = datetime.now()
    base = {"greeting": f"{greeting(now)}, {user.name.split(' ')[0]}", "now": now, "today": today,
            "subjects": subjects}
    if not subjects:
        return render(request, "student/home.html", {**base, "subject": None})

    cur_subject = next((s for s in subjects if s.code == subject), None)
    if cur_subject is None:
        cur_subject = today.subject if today and today.subject in subjects else subjects[0]
    days = visible_days(cur_subject, course)
    subs = submissions_by_day(db, user, [d.id for d in cur_subject.days])
    if day is not None:
        cur_day = next((d for d in days if d.n == day), None)
    else:
        cur_day = today if today in days else None
    if cur_day is None and days:
        # Start on the first open day with nothing handed in yet.
        cur_day = next((d for d in days if not subs.get(d.id)), days[0])

    day_subs = subs.get(cur_day.id, []) if cur_day else []
    cases = shared_cases(cur_day) if cur_day else []
    options = [{
        "href": f"/student?subject={cur_subject.code}&day={d.n}",
        "label": d.topic,
        "n": d.n,
        "chip": day_chip(d, today, subs.get(d.id, [])),
        "selected": cur_day is not None and d.id == cur_day.id,
    } for d in days]
    return render(request, "student/home.html", {
        **base,
        "subject": cur_subject,
        "days": days,
        "day": cur_day,
        "options": options,
        "cases": cases,
        "answered": {s.case_id: s for s in day_subs},
        "progress": subject_progress(cur_subject, subs),
        "is_today": today is not None and cur_day is not None and cur_day.id == today.id,
        "day_type_label": day_type_label,
        "chip": day_chip(cur_day, today, day_subs) if cur_day else None,
    })
