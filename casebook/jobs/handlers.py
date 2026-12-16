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
