"""Save a parsed syllabus into the database.

Replacing a syllabus updates subjects by code and days by number, so cases
and student submissions already made are kept. Days that disappear become
gaps instead of being deleted.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from casebook.models import Course, Day, Subject, utcnow
from casebook.services.day_types import classify


def save_syllabus(
    db: Session,
    course: Course,
    data: dict[str, Any],
    flags: dict[str, list[dict[str, Any]]],
    *,
    source_path: str | None = None,
    filename: str | None = None,
) -> list[Subject]:
    if data.get("course_name"):
        course.name = data["course_name"]
    if source_path:
        course.syllabus_path = source_path
        course.syllabus_filename = filename
        course.uploaded_at = utcnow()

    existing = {s.code: s for s in db.scalars(select(Subject).where(Subject.course_id == course.id))}
    saved: list[Subject] = []
    for order, sd in enumerate(data.get("subjects", []), start=1):
        subject = existing.pop(sd["code"], None)
        if subject is None:
            subject = Subject(course_id=course.id, code=sd["code"], title=sd["title"], order=order, status="ready")
            db.add(subject)
        subject.title = sd["title"]
        subject.order = order
        subject.duration_hours = sd.get("duration_hours")
        subject.ceus = sd.get("ceus")
        subject.description = sd.get("description", "")
        subject.learning_outcome = sd.get("learning_outcome", "")
        subject.assessment = list(sd.get("assessment", []))
        subject.flags = list(flags.get(sd["code"], []))
        db.flush()

        session_hours = sd.get("session_hours") or 2
        expected = (sd.get("duration_hours") or 0) // session_hours or max((d["n"] for d in sd["days"]), default=0)
        by_n = {d["n"]: d for d in sd.get("days", [])}
        current_days = {d.n: d for d in subject.days}
        for n in range(1, max(expected, max(by_n, default=0)) + 1):
            parsed = by_n.get(n)
            day = current_days.pop(n, None)
            if day is None:
                day = Day(subject_id=subject.id, n=n, seq=0)
                db.add(day)
                subject.days.append(day)
            if parsed and parsed.get("topic"):
                day.topic = parsed["topic"]
                day.day_type = parsed.get("day_type") or classify(parsed["topic"])
                day.is_gap = False
            elif not (day.topic and not day.is_gap):
                # Keep a topic the admin already filled in for a gap.
                day.topic = None
                day.day_type = "gap"
                day.is_gap = True
        for leftover in current_days.values():
            leftover.is_gap = True
            leftover.day_type = "gap"
        # A gap the admin already filled is no longer a problem.
        filled = {d.n for d in subject.days if not d.is_gap}
        subject.flags = [f for f in subject.flags if not (f["kind"] == "missing_day" and f.get("day_n") in filled)]
        saved.append(subject)

    db.flush()
    renumber(db, course)
    if course.current_day_id is None:
        first = db.scalar(select(Day).join(Subject).where(Subject.course_id == course.id).order_by(Day.seq).limit(1))
        course.current_day_id = first.id if first else None
    return saved


def renumber(db: Session, course: Course) -> None:
    """Give every day its position in the whole course (Day X of 240)."""
    seq = 0
    subjects = db.scalars(select(Subject).where(Subject.course_id == course.id).order_by(Subject.order)).all()
    for subject in subjects:
        for day in sorted(subject.days, key=lambda d: d.n):
            seq += 1
            day.seq = seq
