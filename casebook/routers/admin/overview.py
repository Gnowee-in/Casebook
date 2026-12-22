"""Admin overview: course status, today's topic, review queue and activity."""

from collections import Counter
from datetime import datetime

from fastapi import Depends, Form, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casebook.db import get_db
from casebook.models import Activity, Day, Rule, Submission, Subject, User
from casebook.routers.deps import admin_router
from casebook.services import progress
from casebook.services.course import current_course, neighbour_days, today_warning, subjects as course_subjects
from casebook.services.marking import OPEN
from casebook.web import redirect, render

router = admin_router()


@router.get("")
def overview(request: Request, db: Session = Depends(get_db)):
    course = current_course(db)
    subjects = course_subjects(db, course)
    today = course.current_day
    students = db.scalar(select(func.count()).select_from(User).where(User.role == "student", User.active.is_(True)))
    total_days = db.scalar(select(func.count()).select_from(Day).join(Subject)
                           .where(Subject.course_id == course.id, Day.is_gap.is_(False))) or 0
    to_confirm = db.scalar(select(func.count()).select_from(Submission).where(Submission.status.in_(OPEN))) or 0
    flagged = db.scalar(select(func.count()).select_from(Submission).where(Submission.status == "flagged")) or 0
    rules = db.scalars(select(Rule).where(Rule.status == "accepted", Rule.active.is_(True))).all()
    pending_rules = db.scalar(select(func.count()).select_from(Rule).where(Rule.status == "pending")) or 0

    today_subs = []
    picks: list[tuple[str, int]] = []
    if today is not None:
        today_subs = db.scalars(select(Submission).where(Submission.day_id == today.id)).all()
        counts = Counter(s.case_id for s in today_subs)
        by_id = {c.id: c for c in today.cases}
        picks = [(f"{by_id[cid].company} · {by_id[cid].title}", n) for cid, n in counts.most_common(3) if cid in by_id]

    review = []
    for s in subjects:
        if s.status not in ("ready", "in_review"):
            continue
        cases = [c for d in s.days for c in d.cases]
        edited = sum(1 for c in cases if c.status == "edited" and c.origin == "ai")
        days = len([d for d in s.days if not d.is_gap])
        if not cases:
            note = "no cases written yet"
        elif edited:
            note = f"{edited} edited by you"
        else:
            note = "not opened yet" if s.status == "ready" else "in review"
        review.append({"s": s, "days": days, "cases": len(cases), "note": note})

    attention = []
    for s in subjects:
        if s.status not in ("approved", "live"):
            continue
        new = sum(1 for d in s.days for c in d.cases if c.shared_at is None)
        if new:
            attention.append({"tone": "amber", "text": f"{new} new {'case' if new == 1 else 'cases'} in {s.code} not shared with students yet.",
                              "action": "Open", "href": f"/admin/subjects/{s.code}"})
    if flagged:
        attention.append({"tone": "red", "text": f"{flagged} answer{'s' if flagged != 1 else ''} flagged: the AI wasn’t confident.",
                          "action": "Review", "href": "/admin/marking?tab=flagged"})
    if pending_rules:
        attention.append({"tone": "blue", "text": f"{pending_rules} suggested rule{'s' if pending_rules != 1 else ''} waiting for you.",
                          "action": "Open AI rules", "href": "/admin/rules"})
    activity = db.scalars(select(Activity).order_by(Activity.created_at.desc(), Activity.id.desc()).limit(6)).all()
    approved = sum(1 for s in subjects if s.status in ("approved", "live"))
    ranking = progress.class_ranking(db)
    day_before, day_after = neighbour_days(db, course)
    return render(request, "admin/overview.html", {
        "course": course, "now": datetime.now(), "students": students or 0, "subjects": subjects,
        "approved": approved, "waiting": sum(1 for s in subjects if s.status in ("ready", "in_review")),
        "today": today, "total_days": total_days, "to_confirm": to_confirm, "flagged": flagged,
        "writing_rules": sum(1 for r in rules if r.kind == "writing"),
        "marking_rules": sum(1 for r in rules if r.kind == "marking"),
        "today_subs": today_subs, "picks": picks, "review": review[:4], "attention": attention[:5],
        "activity": activity, "ranking": ranking, "class_avg": progress.class_average(ranking),
        "by_day": progress.class_by_day(db),
        "day_before": day_before, "day_after": day_after,
        "today_note": today_warning(today) if today else None,
    })


@router.post("/today")
def set_today(request: Request, day_id: int = Form(...), back: str = Form("/admin"), db: Session = Depends(get_db)):
    """Move the class to another day. It opens first for students and gets the Today badge."""
    course = current_course(db)
    day = db.get(Day, day_id)
    if day is None or day.subject.course_id != course.id or day.is_gap:
        raise HTTPException(404, "That day isn't in the course.")
    course.current_day_id = day.id
    label = f"{day.subject.code} Day {day.n}"
    db.add(Activity(actor="Admin", text=f"Moved students to {label}", kind="info",
                    link=f"/admin/subjects/{day.subject.code}?day={day.n}"))
    db.commit()
    note = today_warning(day)
    message = f"Students are now on {label}." + (f" {note}" if note else "")
    if not back.startswith("/admin"):
        back = "/admin"
    return redirect(request, back, toast=message, toast_kind="warning" if note else "success")
