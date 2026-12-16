"""Marking queue and confirm-marks helpers shared by the admin pages and seed."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from casebook.config import settings
from casebook.models import Case, Day, Job, Submission, Subject, utcnow

OPEN = ("submitted", "ai_marked", "flagged")
TABS = {
    "confirm": ("To confirm", OPEN),
    "flagged": ("Flagged", ("flagged",)),
    "confirmed": ("Confirmed", ("confirmed",)),
}


def queue_query(statuses: tuple[str, ...], subject_code: str | None = None, day_n: int | None = None):
    q = (select(Submission).join(Day, Submission.day_id == Day.id).join(Subject, Day.subject_id == Subject.id)
         .where(Submission.status.in_(statuses))
         .options(joinedload(Submission.student), joinedload(Submission.case), joinedload(Submission.day)))
    if subject_code:
        q = q.where(Subject.code == subject_code)
    if day_n:
        q = q.where(Day.n == day_n)
    if statuses == ("confirmed",):
        return q.order_by(Submission.confirmed_at.desc(), Submission.id.desc())
    return q.order_by(Submission.submitted_at, Submission.id)


def low_questions(sub: Submission) -> list[str]:
    low = settings.low_confidence
    return [f"Q{q['n']}" for q in sub.per_question or [] if q.get("confidence") is not None and q["confidence"] < low]


def confidence_label(sub: Submission) -> tuple[str, str]:
    if sub.status == "submitted":
        if sub.error:
            return ("AI failed", "badge-red")
        return ("Marking", "badge-blue") if settings.ai_enabled else ("Mark by hand", "badge-amber")
    low = low_questions(sub)
    if low:
        return (f"Low on {', '.join(low)}", "badge-red")
    return ("High", "badge-green")


def questions_for(sub: Submission) -> list[dict[str, Any]]:
    """Per-question marks to show. Falls back to an unmarked skeleton when the
    AI hasn't marked (no key, failed, or still running)."""
    if sub.per_question:
        return sub.per_question
    from casebook.ai.graphs.marking import skeleton

    return skeleton(sub)


def question_total(q: dict[str, Any], key: str = "marks") -> float | None:
    vals = [c.get(key) for c in q["criteria"]]
    if any(v is None for v in vals):
        return None
    return sum(vals)


def ai_total(questions: list[dict[str, Any]]) -> float | None:
    totals = [question_total(q, "ai") for q in questions]
    return None if any(t is None for t in totals) else sum(totals)


def apply_marks(questions: list[dict[str, Any]], form: dict[str, str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Read m_<q>_<i> fields into a copy of the questions. Returns errors for
    blank or out-of-range marks."""
    errors: list[str] = []
    out = []
    for q in questions:
        q = {**q, "criteria": [dict(c) for c in q["criteria"]]}
        for i, c in enumerate(q["criteria"]):
            raw = (form.get(f"m_{q['n']}_{i}") or "").strip()
            if raw == "":
                errors.append(f"Give a mark for Q{q['n']} {c['label']}.")
                continue
            try:
                val = round(float(raw) * 2) / 2
            except ValueError:
                errors.append(f"Q{q['n']} {c['label']}: {raw} isn't a number.")
                continue
            if not 0 <= val <= c["max"]:
                errors.append(f"Q{q['n']} {c['label']} must be between 0 and {c['max']}.")
                continue
            c["marks"] = val
        out.append(q)
    return out, errors


def changes_text(questions: list[dict[str, Any]], only_q: int | None = None) -> str:
    """AI vs teacher marks for criteria the teacher changed."""
    lines = []
    for q in questions:
        if only_q is not None and q["n"] != only_q:
            continue
        for c in q["criteria"]:
            if c.get("ai") is not None and c.get("marks") is not None and c["marks"] != c["ai"]:
                lines.append(
                    f"Q{q['n']} ({q['text']}) criterion '{c['label']}' (max {c['max']}): AI gave {c['ai']:g}, "
                    f"teacher gave {c['marks']:g}. AI reason: {c.get('reason') or '-'}. "
                    f"Answer: {q.get('answer', '')[:1200]}"
                )
    return "\n".join(lines)


def confirm(sub: Submission, questions: list[dict[str, Any]], feedback: str) -> None:
    sub.per_question = questions
    sub.teacher_total = sum(question_total(q) or 0 for q in questions)
    if sub.ai_total is None:
        sub.ai_total = ai_total(questions)
    sub.feedback = feedback.strip()
    sub.status = "confirmed"
    sub.flagged = False
    sub.error = None
    sub.confirmed_at = utcnow()
    sub.seen_at = None


def active_mark_job(db: Session, sub_id: int) -> Job | None:
    jobs = db.scalars(select(Job).where(Job.kind == "mark", Job.status.in_(["queued", "running"]))).all()
    return next((j for j in jobs if int(j.payload.get("submission_id", 0)) == sub_id), None)


def case_context(case: Case) -> str:
    day = case.day
    return (f"Subject {day.subject.label}, Day {day.n} ({day.day_type}): {day.topic}. "
            f"Case: {case.company}, {case.title}.")
