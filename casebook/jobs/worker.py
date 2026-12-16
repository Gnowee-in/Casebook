"""A small in-process job queue backed by the `jobs` table.

Routes call `enqueue()`; the worker loop started in the app lifespan claims
queued jobs and runs the matching async handler. Handlers report progress with
`JobContext.update()`, which the progress partial polls.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from casebook.db import session_scope
from casebook.models import Job, utcnow

log = logging.getLogger("casebook.jobs")

Handler = Callable[["JobContext"], Awaitable[dict[str, Any] | None]]
HANDLERS: dict[str, Handler] = {}

MAX_PARALLEL_JOBS = 2


def handler(kind: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn

    return register


class JobContext:
    def __init__(self, job_id: int, kind: str, payload: dict[str, Any]) -> None:
        self.job_id = job_id
        self.kind = kind
        self.payload = payload

    def update(self, **fields: Any) -> None:
        """Merge fields into the job's progress JSON."""
        with session_scope() as db:
            job = db.get(Job, self.job_id)
            if job is None:
                return
            progress = dict(job.progress or {})
            progress.update(fields)
            job.progress = progress

    def detail(self, key: str, text: str, *, warnings: int = 0, step: str | None = None) -> None:
        """Set the line shown under one step, and optionally move to the next step."""
        with session_scope() as db:
            job = db.get(Job, self.job_id)
            if job is None:
                return
            progress = dict(job.progress or {})
            details = dict(progress.get("details", {}))
            details[key] = {"text": text, "warnings": warnings}
            progress["details"] = details
            if step:
                progress["step"] = step
            job.progress = progress

    def warn(self, message: str) -> None:
        with session_scope() as db:
            job = db.get(Job, self.job_id)
            if job is None:
                return
            progress = dict(job.progress or {})
            progress["warnings"] = [*progress.get("warnings", []), message]
            job.progress = progress

    def advance(self, by: int = 1, **fields: Any) -> None:
        with session_scope() as db:
            job = db.get(Job, self.job_id)
            if job is None:
                return
            progress = dict(job.progress or {})
            progress["done"] = int(progress.get("done", 0)) + by
            progress.update(fields)
            job.progress = progress


def enqueue(
    db: Session,
    kind: str,
    payload: dict[str, Any] | None = None,
    *,
    steps: list[tuple[str, str]] | None = None,
    message: str = "",
) -> Job:
    progress: dict[str, Any] = {"done": 0, "total": 0, "warnings": [], "message": message}
    if steps:
        progress["steps"] = [{"key": k, "label": label} for k, label in steps]
        progress["step"] = steps[0][0]
    job = Job(kind=kind, payload=payload or {}, progress=progress)
    db.add(job)
    db.commit()
    worker.wake()
    return job


class Worker:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._event: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._running: set[asyncio.Task] = set()

    async def start(self) -> None:
        from casebook.jobs import handlers  # noqa: F401  (register handlers)

        self._loop = asyncio.get_running_loop()
        self._event = asyncio.Event()
        with session_scope() as db:
            # Jobs that were running when the server stopped start again.
            # Graph jobs resume from their LangGraph checkpoint.
            db.execute(update(Job).where(Job.status == "running").values(status="queued"))
        self._task = asyncio.create_task(self._run_loop(), name="casebook-worker")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        for task in list(self._running):
            task.cancel()

    def wake(self) -> None:
        """Safe to call from any thread."""
        if self._loop and self._event:
            self._loop.call_soon_threadsafe(self._event.set)

    def _claim(self) -> tuple[int, str, dict[str, Any]] | None:
        with session_scope() as db:
            job = db.scalar(select(Job).where(Job.status == "queued").order_by(Job.id).limit(1))
            if job is None:
                return None
            job.status = "running"
            job.started_at = job.started_at or utcnow()
            return job.id, job.kind, dict(job.payload or {})

    async def _run_loop(self) -> None:
        assert self._event is not None
        while True:
            if len(self._running) < MAX_PARALLEL_JOBS:
                claimed = self._claim()
                if claimed:
                    task = asyncio.create_task(self._run(*claimed))
                    self._running.add(task)
                    task.add_done_callback(self._running.discard)
                    continue
            self._event.clear()
            try:
                await asyncio.wait_for(self._event.wait(), timeout=2.0)
            except TimeoutError:
                pass

    async def _run(self, job_id: int, kind: str, payload: dict[str, Any]) -> None:
        fn = HANDLERS.get(kind)
        ctx = JobContext(job_id, kind, payload)
        try:
            if fn is None:
                raise RuntimeError(f"No handler for job kind {kind!r}")
            result = await fn(ctx)
            with session_scope() as db:
                job = db.get(Job, job_id)
                if job:
                    job.status = "done"
                    job.result = result or {}
                    job.finished_at = utcnow()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # report every failure on the job itself
            log.exception("Job %s (%s) failed", job_id, kind)
            with session_scope() as db:
                job = db.get(Job, job_id)
                if job:
                    job.status = "failed"
                    job.error = str(exc) or exc.__class__.__name__
                    job.finished_at = utcnow()
        finally:
            self.wake()


worker = Worker()
