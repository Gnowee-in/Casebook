"""Sidebar badge counts."""

from sqlalchemy import func, select

from casebook.db import SessionLocal
from casebook.models import Submission, Subject, User


def nav_counts(user: User) -> dict[str, int]:
    with SessionLocal() as db:
        if user.is_admin:
            to_review = db.scalar(
                select(func.count()).select_from(Subject).where(Subject.status.in_(("ready", "in_review")))
            )
            to_mark = db.scalar(
                select(func.count())
                .select_from(Submission)
                .where(Submission.status.in_(("ai_marked", "flagged", "submitted")))
            )
            return {"review": to_review or 0, "marking": to_mark or 0}
        new_results = db.scalar(
            select(func.count())
            .select_from(Submission)
            .where(
                Submission.student_id == user.id,
                Submission.status == "confirmed",
                Submission.seen_at.is_(None),
            )
        )
        return {"results_new": new_results or 0}
