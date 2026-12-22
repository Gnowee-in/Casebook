"""Job handlers. Each one is registered with @handler("kind")."""

import asyncio

from casebook.ai.checkpoint import run_graph
from casebook.config import settings
from casebook.db import session_scope
from casebook.jobs.worker import JobContext, handler
from casebook.models import Activity, Subject


@handler("noop")
async def noop(ctx: JobContext) -> dict:
    """Test job: counts to `n` slowly. Useful to check the progress UI."""
    total = int(ctx.payload.get("n", 5))
    ctx.update(total=total, message="Counting")
    for _ in range(total):
        await asyncio.sleep(0.5)
        ctx.advance()
    return {"message": "Done counting"}


@handler("parse_syllabus")
async def parse_syllabus(ctx: JobContext) -> dict:
    from casebook.ai.graphs import syllabus

    await run_graph(
        syllabus.build(),
        {
            "job_id": ctx.job_id,
            "path": ctx.payload["path"],
            "filename": ctx.payload.get("filename", ""),
            "write_cases": ctx.payload.get("write_cases", "first"),
        },
        f"job-{ctx.job_id}",
    )
    return {"message": "Syllabus saved.", "href": "/admin/syllabus", "link_label": "See what was found"}


@handler("generate")
async def generate(ctx: JobContext) -> dict:
    """Write (or rewrite) cases for one subject. Payload: subject_id, mode
    (fill | ai_drafts | all), optional day_ids."""
    from casebook.ai.graphs import casegen

    subject_id = int(ctx.payload["subject_id"])
    mode = ctx.payload.get("mode", "fill")
    await run_graph(
        casegen.build(),
        {
            "job_id": ctx.job_id,
            "subject_id": subject_id,
            "mode": mode,
            "only_day_ids": ctx.payload.get("day_ids") or [],
            "per_day": int(ctx.payload.get("per_day") or 0),
            "own_progress": True,
        },
        f"job-{ctx.job_id}",
        max_concurrency=settings.ai_concurrency,
    )
    with session_scope() as db:
        subject = db.get(Subject, subject_id)
        verb = "Rewrote" if mode != "fill" else "Wrote"
        db.add(Activity(actor="AI", text=f"{verb} cases for {subject.label}", kind="cases",
                        link=f"/admin/subjects/{subject.code}"))
        href = f"/admin/subjects/{subject.code}"
    return {"message": "Cases written.", "href": href, "link_label": "Review cases"}


@handler("regenerate_case")
async def regenerate_case(ctx: JobContext) -> dict:
    """Rewrite one case in place: same case, same place in the day, new
    content. The old text is kept as a revision. If the AI fails, the case
    is left as it was."""
    from sqlalchemy import func, select

    from casebook.ai.graphs import casegen
    from casebook.models import CaseRevision, Day

    day_id, idx, case_id = int(ctx.payload["day_id"]), int(ctx.payload["idx"]), int(ctx.payload["case_id"])

    def rewrites(db) -> int:
        return db.scalar(select(func.count()).select_from(CaseRevision)
                         .where(CaseRevision.case_id == case_id, CaseRevision.source == "regenerate")) or 0

    with session_scope() as db:
        before = rewrites(db)
    await run_graph(
        casegen.build(),
        {"job_id": ctx.job_id, "subject_id": int(ctx.payload["subject_id"]), "mode": "fill",
         "only_day_ids": [day_id], "own_progress": True, "replace_case_id": case_id},
        f"job-{ctx.job_id}",
    )
    with session_scope() as db:
        if rewrites(db) == before:
            raise RuntimeError("The AI didn't write a new version, so the case is unchanged.")
        day = db.get(Day, day_id)
        href = f"/admin/subjects/{day.subject.code}?day={day.n}&case={idx}"
    return {"message": "Case rewritten.", "href": href, "link_label": "Show it"}


@handler("mark")
async def mark(ctx: JobContext) -> dict:
    """AI-mark one submission. A failure is kept on the submission so the
    teacher can mark by hand or ask again."""
    from casebook.ai.graphs import marking
    from casebook.models import Submission

    sub_id = int(ctx.payload["submission_id"])
    ctx.update(message="Marking")
    try:
        await run_graph(marking.build(), {"submission_id": sub_id}, f"mark-{sub_id}-{ctx.job_id}",
                        max_concurrency=settings.ai_concurrency)
    except Exception as exc:
        with session_scope() as db:
            sub = db.get(Submission, sub_id)
            if sub is not None and sub.status != "confirmed":
                sub.error = f"The AI couldn't mark this answer: {exc}"[:500]
        raise
    return {"message": "Marked.", "href": f"/admin/submissions/{sub_id}", "link_label": "Check the marks"}
