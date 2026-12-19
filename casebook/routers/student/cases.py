"""Student case page: read the case, get the template, upload, check and submit."""

import secrets
import shutil
from pathlib import Path

from fastapi import Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from casebook.config import settings
from casebook.db import get_db
from casebook.jobs.worker import enqueue
from casebook.models import Activity, Case, Submission, User
from casebook.routers.deps import student_router
from casebook.services.course import current_course
from casebook.services.day_types import label as day_type_label
from casebook.services.docx_template import answer_template
from casebook.services.pdf import check_answer_pdf
from casebook.services.student import can_see_case
from casebook.services.uploads import UploadError, human_size, safe_name, save_pdf
from casebook.web import render

router = student_router()

PENDING = "answers/pending"


def _case(db: Session, request: Request, case_id: int) -> Case:
    case = db.get(Case, case_id)
    if case is None or not can_see_case(case, current_course(db)):
        raise HTTPException(404, "That case isn't open.")
    return case


def _my_submission(db: Session, user: User, case: Case) -> Submission | None:
    return db.scalar(select(Submission).where(Submission.student_id == user.id, Submission.day_id == case.day_id))


def headings_text(n: int) -> str:
    return f"Q1–Q{n}"


def _panel(request: Request, case: Case, state: str, **ctx):
    return render(request, "student/partials/upload_panel.html", {
        "case": case, "state": state, "qn": len(case.questions), "human_size": human_size, **ctx})


@router.get("/cases/{case_id}")
def case_page(request: Request, case_id: int, db: Session = Depends(get_db)):
    user: User = request.state.user
    case = _case(db, request, case_id)
    sub = _my_submission(db, user, case)
    return render(request, "student/case.html", {
        "case": case, "day": case.day, "subject": case.day.subject, "sub": sub, "qn": len(case.questions),
        "state": "submitted" if sub and sub.case_id == case.id else "empty", "human_size": human_size,
        "day_type_label": day_type_label,
    })


@router.get("/cases/{case_id}/template.docx")
def template(request: Request, case_id: int, db: Session = Depends(get_db)):
    case = _case(db, request, case_id)
    data = answer_template(case, request.state.user)
    name = f"answer-template-day{case.day.n}.docx"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/cases/{case_id}/panel")
def panel(request: Request, case_id: int, db: Session = Depends(get_db)):
    case = _case(db, request, case_id)
    sub = _my_submission(db, request.state.user, case)
    if sub and sub.case_id == case.id:
        return _panel(request, case, "submitted", sub=sub)
    return _panel(request, case, "empty")


@router.post("/cases/{case_id}/check")
async def check(request: Request, case_id: int, file: UploadFile = File(...), db: Session = Depends(get_db)):
    user: User = request.state.user
    case = _case(db, request, case_id)
    if _my_submission(db, user, case):
        return _panel(request, case, "locked")
    name = file.filename or "answer.pdf"
    try:
        path, size = await save_pdf(file, PENDING)
    except UploadError as exc:
        return _panel(request, case, "rejected", name=name, reason=str(exc))
    token = f"s{user.id}_{secrets.token_hex(8)}.pdf"
    final = path.with_name(token)
    path.rename(final)
    result = check_answer_pdf(final, len(case.questions))
    info = {"name": name, "token": token, "pages": result.pages, "size": size}
    if result.error:
        final.unlink(missing_ok=True)
        return _panel(request, case, "rejected", reason=result.error, **info)
    if result.is_scanned:
        final.unlink(missing_ok=True)
        return _panel(request, case, "scanned", **info)
    if result.missing_headings:
        return _panel(request, case, "missing", found=result.headings_found, missing=result.missing_headings, **info)
    return _panel(request, case, "ready", found=result.headings_found, **info)


@router.post("/cases/{case_id}/submit")
def submit(request: Request, case_id: int, token: str = Form(...), name: str = Form("answer.pdf"),
           db: Session = Depends(get_db)):
    user: User = request.state.user
    case = _case(db, request, case_id)
    if not token.startswith(f"s{user.id}_") or "/" in token or ".." in token:
        raise HTTPException(400, "Upload the file again.")
    pending = settings.upload_dir / PENDING / token
    if not pending.exists():
        return _panel(request, case, "rejected", name=name, reason="That upload expired. Choose the file again.")
    if _my_submission(db, user, case):
        return _panel(request, case, "locked")
    result = check_answer_pdf(pending, len(case.questions))
    if result.is_scanned or result.error:
        return _panel(request, case, "scanned", name=name)

    sub = Submission(student_id=user.id, day_id=case.day_id, case_id=case.id, pdf_path="", pdf_name=safe_name(name),
                     pages=result.pages, size_bytes=pending.stat().st_size, missing_headings=result.missing_headings,
                     extracted_text=result.text, status="submitted")
    db.add(sub)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return _panel(request, case, "locked")
    target = settings.upload_dir / "answers" / f"{sub.id}.pdf"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(pending), target)
    sub.pdf_path = str(target)
    db.add(Activity(actor=user.name, text=f"{user.name} submitted {case.day.subject.code} Day {case.day.n} "
                    f"({case.company})", kind="submission", link=f"/admin/submissions/{sub.id}"))
    db.commit()
    if settings.ai_enabled:
        enqueue(db, "mark", {"submission_id": sub.id}, message="Marking")
    return _panel(request, case, "submitted", sub=sub)


@router.get("/submissions/{sub_id}/pdf")
def my_pdf(request: Request, sub_id: int, db: Session = Depends(get_db)):
    sub = db.get(Submission, sub_id)
    if sub is None or sub.student_id != request.state.user.id or not Path(sub.pdf_path).exists():
        raise HTTPException(404, "That file isn't available.")
    return FileResponse(sub.pdf_path, media_type="application/pdf", filename=sub.pdf_name)
