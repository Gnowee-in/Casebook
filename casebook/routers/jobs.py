"""Progress partial for background jobs (polled by HTMX)."""

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from casebook.db import get_db
from casebook.models import Job
from casebook.routers.deps import admin_router
from casebook.web import render

router = admin_router()


@router.get("/jobs/{job_id}")
def job_progress(request: Request, job_id: int, compact: bool = False, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "That job no longer exists.")
    result = job.result or {}
    trigger = ({"jobDone": {"id": job.id, "kind": job.kind, "message": result.get("message", "")}}
               if job.status == "done" else None)
    return render(request, "partials/job_progress.html", {"job": job, "compact": compact}, trigger=trigger)
