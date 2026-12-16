"""Course-level lookups shared by admin and student pages."""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casebook.models import Case, Course, Day, Subject

ASSESSMENT_SHORT = {
    "assignment": "Assign.",
    "assignments": "Assign.",
    "attendance": "Attend.",
    "mcq": "MCQ",
    "mcq exam": "MCQ",
    "seminar": "Seminar",
}


def current_course(db: Session) -> Course:
    course = db.scalar(select(Course).order_by(Course.id).limit(1))
    if course is None:
        course = Course(name="PG Diploma in Human Resource Management", settings={})
        db.add(course)
        db.flush()
    return course


def course_settings(course: Course) -> dict[str, Any]:
    s = {"cases_per_day": 10, "questions_per_case": 4, "marks_per_question": 5, "apply_rules": True,
         "style_sample_path": None, "style_sample_name": None}
    s.update(course.settings or {})
    return s


def short_assessment(parts: list[dict[str, Any]]) -> str:
    out = []
    for p in parts or []:
        name = str(p.get("component", "")).strip()
        key = name.lower()
        key = key.split(" ", 1)[1] if key[:1].isdigit() and " " in key else key
        out.append(f"{ASSESSMENT_SHORT.get(key, name)} {p.get('marks')}")
    return " · ".join(out)


def subjects(db: Session, course: Course) -> list[Subject]:
    return list(db.scalars(select(Subject).where(Subject.course_id == course.id).order_by(Subject.order)))


def case_counts(db: Session, course: Course) -> dict[int, int]:
    rows = db.execute(
        select(Day.subject_id, func.count(Case.id)).join(Case, Case.day_id == Day.id)
        .join(Subject, Subject.id == Day.subject_id).where(Subject.course_id == course.id).group_by(Day.subject_id)
    ).all()
    return {sid: n for sid, n in rows}


@dataclass
class SubjectRow:
    subject: Subject
    days_found: int
    days_total: int
    cases: int
    marking: str
    is_current: bool
    current_day_n: int | None


def syllabus_rows(db: Session, course: Course) -> list[SubjectRow]:
    counts = case_counts(db, course)
    current = course.current_day
    rows = []
    for s in subjects(db, course):
        found = sum(1 for d in s.days if not d.is_gap)
        rows.append(SubjectRow(
            subject=s, days_found=found, days_total=len(s.days), cases=counts.get(s.id, 0),
            marking=short_assessment(s.assessment), is_current=bool(current and current.subject_id == s.id),
            current_day_n=current.n if current and current.subject_id == s.id else None,
        ))
    return rows
