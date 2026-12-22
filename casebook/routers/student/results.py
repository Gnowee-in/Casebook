"""Student results: marks and feedback for every case they've done."""

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from casebook.db import get_db
from casebook.models import Submission, User, utcnow
from casebook.routers.deps import student_router
from casebook.services.course import current_course
from casebook.services.student import visible_days, visible_subjects
from casebook.web import render

router = student_router()


def _average(subs: list[Submission]) -> float | None:
    done = [s.final_total for s in subs if s.final_total is not None]
    return sum(done) / len(done) if done else None


@router.get("/results")
def results(request: Request, subject: str | None = None, db: Session = Depends(get_db)):
    user: User = request.state.user
    course = current_course(db)
    mine = db.scalars(select(Submission).where(Submission.student_id == user.id)).all()
    subjects = visible_subjects(db, course)
    with_work = {s.day.subject_id for s in mine}
    cur = next((s for s in subjects if s.code == subject), None)
    if cur is None:
        today = course.current_day
        cur = next((s for s in subjects if today and s.id == today.subject_id and s.id in with_work), None)
        cur = cur or next((s for s in subjects if s.id in with_work), None) or (subjects[0] if subjects else None)
    rows = sorted([s for s in mine if cur and s.day.subject_id == cur.id],
                  key=lambda s: (s.day.n, s.submitted_at), reverse=True)
    total_days = len([d for d in cur.days if not d.is_gap]) if cur else 0
    open_days = visible_days(cur, course) if cur else []
    done_ids = {s.day_id for s in rows}
    not_done_open = [d for d in open_days if d.id not in done_ids]
    today = course.current_day
    return render(request, "student/results.html", {
        "subjects": subjects, "subject": cur, "rows": rows, "total_days": total_days,
        "subject_avg": _average(rows), "course_avg": _average(list(mine)),
        "max_total": rows[0].max_total if rows else 20,
        "done_days": len(done_ids), "left": total_days - len(done_ids), "today_open": today is not None and any(d.id == today.id for d in not_done_open),
        "today": today,
    })


@router.get("/results/{sub_id}")
def result(request: Request, sub_id: int, db: Session = Depends(get_db)):
    user: User = request.state.user
    sub = db.get(Submission, sub_id)
    if sub is None or sub.student_id != user.id:
        raise HTTPException(404, "That result doesn't exist.")
    if sub.status != "confirmed":
        return render(request, "student/result_pending.html", {"sub": sub, "case": sub.case, "day": sub.day})
    if sub.seen_at is None and request.headers.get("HX-Preloaded") != "true":
        sub.seen_at = utcnow()
        db.commit()
    course = current_course(db)
    today = course.current_day
    today_done = today is not None and db.scalar(
        select(Submission.id).where(Submission.student_id == user.id, Submission.day_id == today.id)) is not None
    return render(request, "student/result.html", {
        "sub": sub, "case": sub.case, "day": sub.day, "questions": sub.per_question or [],
        "show_today": today is not None and not today_done,
    })
