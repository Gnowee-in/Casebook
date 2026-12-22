"""What a student can see: approved subjects up to today's, and days up to today."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from casebook.models import Case, Course, Day, Submission, Subject, User

VISIBLE_STATUSES = ("approved", "live")


def visible_subjects(db: Session, course: Course) -> list[Subject]:
    today = course.current_day
    if today is None:
        return []
    order = today.subject.order
    subjects = db.scalars(select(Subject).where(Subject.course_id == course.id, Subject.order <= order,
                                                Subject.status.in_(VISIBLE_STATUSES)).order_by(Subject.order.desc()))
    return list(subjects)


def shared_cases(day: Day) -> list[Case]:
    """The cases of a day that the admin has shared with students."""
    return sorted((c for c in day.cases if c.shared_at is not None), key=lambda c: c.idx)


def visible_days(subject: Subject, course: Course) -> list[Day]:
    today = course.current_day
    if today is None or subject.status not in VISIBLE_STATUSES:
        return []
    days = [d for d in sorted(subject.days, key=lambda d: d.n) if not d.is_gap and shared_cases(d)]
    if subject.id == today.subject_id:
        days = [d for d in days if d.n <= today.n]
    elif subject.order > today.subject.order:
        return []
    return days


def can_see_day(day: Day, course: Course) -> bool:
    return day in visible_days(day.subject, course)


def can_see_case(case: Case, course: Course) -> bool:
    return case.shared_at is not None and can_see_day(case.day, course)


def submissions_by_day(db: Session, student: User, day_ids: list[int] | None = None) -> dict[int, list[Submission]]:
    """A student's answers grouped by day. A day can have several: one per case."""
    q = select(Submission).where(Submission.student_id == student.id).order_by(Submission.submitted_at)
    if day_ids is not None:
        q = q.where(Submission.day_id.in_(day_ids))
    out: dict[int, list[Submission]] = {}
    for s in db.scalars(q):
        out.setdefault(s.day_id, []).append(s)
    return out


@dataclass
class Progress:
    done: int
    total: int
    average: float | None
    max_marks: int


def subject_progress(subject: Subject, subs: dict[int, list[Submission]]) -> Progress:
    """Topics with at least one answer, and the average of every confirmed answer."""
    days = [d for d in subject.days if not d.is_gap]
    done = [d for d in days if subs.get(d.id)]
    confirmed = [s for d in done for s in subs[d.id] if s.status == "confirmed" and s.final_total is not None]
    avg = sum(s.final_total for s in confirmed) / len(confirmed) if confirmed else None
    max_marks = confirmed[0].max_total if confirmed else 20
    return Progress(done=len(done), total=len(days), average=avg, max_marks=max_marks)
