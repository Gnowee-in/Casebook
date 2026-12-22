"""Syllabus page, upload with staged progress, and adding a topic to a day the syllabus skipped."""

from fastapi import Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from casebook.ai.graphs.syllabus import STEPS
from casebook.db import get_db
from casebook.jobs.worker import enqueue
from casebook.models import Activity, Day, Job, Rule, Subject
from casebook.routers.deps import admin_router
from casebook.services.course import course_settings, current_course, syllabus_rows
from casebook.services.day_types import classify
from casebook.services.pdf import page_texts
from casebook.services.uploads import UploadError, human_size, save_pdf
from casebook.web import redirect, render

router = admin_router()

MAX_CASES_PER_DAY = 100

def _subject(db: Session, code: str) -> Subject:
    course = current_course(db)
    subject = db.scalar(select(Subject).where(Subject.course_id == course.id, Subject.code == code))
    if subject is None:
        raise HTTPException(404, "That subject doesn't exist.")
    return subject


@router.get("/syllabus")
def page(request: Request, db: Session = Depends(get_db)):
    course = current_course(db)
    rows = syllabus_rows(db, course)
    active_job = db.scalar(select(Job).where(Job.kind == "parse_syllabus", Job.status.in_(["queued", "running"]))
                           .order_by(Job.id.desc()).limit(1))
    ctx = {
        "course": course,
        "rows": rows,
        "total_days": sum(r.days_found for r in rows),
        "total_cases": sum(r.cases for r in rows),
        "total_hours": sum(r.subject.duration_hours or 0 for r in rows),
        "total_ceus": sum(r.subject.ceus or 0 for r in rows),
        "active_job": active_job,
    }
    return render(request, "admin/syllabus.html", ctx)


@router.get("/syllabus/upload")
def upload_page(request: Request, job: int | None = None, db: Session = Depends(get_db)):
    course = current_course(db)
    current_job = db.get(Job, job) if job else db.scalar(
        select(Job).where(Job.kind == "parse_syllabus", Job.status.in_(["queued", "running"])).order_by(Job.id.desc()).limit(1)
    )
    rule_count = len(db.scalars(select(Rule.id).where(Rule.kind == "writing", Rule.status == "accepted", Rule.active.is_(True))).all())
    return render(request, "admin/upload.html", {
        "course": course, "cfg": course_settings(course), "job": current_job, "rule_count": rule_count,
        "has_subjects": bool(course.subjects),
    })


@router.post("/syllabus/upload")
async def upload(
    request: Request,
    file: UploadFile | None = File(None),
    style: UploadFile | None = File(None),
    cases_per_day: int = Form(10),
    questions_per_case: int = Form(4),
    marks_per_question: int = Form(5),
    apply_rules: bool = Form(False),
    write_cases: str = Form("pick"),
    clear_style: bool = Form(False),
    settings_only: bool = Form(False),
    db: Session = Depends(get_db),
):
    course = current_course(db)
    cfg = course_settings(course)
    errors = []
    if not 1 <= cases_per_day <= MAX_CASES_PER_DAY:
        errors.append(f"Cases per day must be between 1 and {MAX_CASES_PER_DAY}.")
    if not 1 <= questions_per_case <= 9:
        errors.append("Questions must be between 1 and 9.")
    if not 1 <= marks_per_question <= 50:
        errors.append("Marks each must be between 1 and 50.")
    if write_cases not in ("pick", "first", "all", "none"):
        write_cases = "pick"

    has_file = file is not None and file.filename and not settings_only
    saved = None
    if has_file:
        try:
            path, size = await save_pdf(file, "syllabus", max_mb=50)
            texts = page_texts(path)
            if sum(len(t.strip()) for t in texts) < 200:
                path.unlink(missing_ok=True)
                raise UploadError("This PDF has no typed text. Upload the original document, not a scan.")
            saved = (path, size, len(texts), file.filename)
        except UploadError as exc:
            errors.append(str(exc))
        except Exception:
            errors.append("This file isn't a readable PDF.")
    elif not course.subjects:
        errors.append("Choose the syllabus PDF to upload.")

    if style is not None and style.filename and not errors:
        try:
            spath, _ = await save_pdf(style, "style", max_mb=50)
            cfg["style_sample_path"], cfg["style_sample_name"] = str(spath), style.filename
        except UploadError as exc:
            errors.append(f"Style sample: {exc}")
    elif clear_style:
        cfg["style_sample_path"] = cfg["style_sample_name"] = None

    if errors:
        return render(request, "admin/upload.html", {
            "course": course, "cfg": {**cfg, "cases_per_day": cases_per_day, "questions_per_case": questions_per_case,
                                      "marks_per_question": marks_per_question},
            "job": None, "errors": errors, "rule_count": 0, "has_subjects": bool(course.subjects),
        }, status_code=422)

    cfg.update(cases_per_day=cases_per_day, questions_per_case=questions_per_case,
               marks_per_question=marks_per_question, apply_rules=apply_rules)
    course.settings = cfg
    if not saved:
        db.commit()
        return redirect(request, "/admin/syllabus", toast="Case settings saved.")

    path, size, pages, name = saved
    job = enqueue(db, "parse_syllabus",
                  {"path": str(path), "filename": name, "write_cases": write_cases, "size": size, "pages": pages},
                  steps=STEPS)
    return redirect(request, f"/admin/syllabus/upload?job={job.id}")


# Fixes ----------------------------------------------------------------------

@router.get("/syllabus/days/{day_id}/topic")
def topic_dialog(request: Request, day_id: int, db: Session = Depends(get_db)):
    day = db.get(Day, day_id)
    if day is None:
        raise HTTPException(404, "That day doesn't exist.")
    days = sorted(day.subject.days, key=lambda d: d.n)
    i = days.index(day)
    return render(request, "admin/dialogs/day_topic.html", {
        "day": day, "prev": days[i - 1] if i > 0 else None, "next": days[i + 1] if i + 1 < len(days) else None,
    })


@router.post("/syllabus/days/{day_id}/topic")
def save_topic(request: Request, day_id: int, topic: str = Form(""), db: Session = Depends(get_db)):
    day = db.get(Day, day_id)
    if day is None:
        raise HTTPException(404, "That day doesn't exist.")
    topic = " ".join(topic.split())
    if len(topic) < 3:
        raise HTTPException(422, "Write the topic for this day.")
    day.topic = topic
    day.day_type = classify(topic)
    day.is_gap = False
    subject = day.subject
    subject.flags = [f for f in subject.flags or [] if not (f["kind"] == "missing_day" and f.get("day_n") == day.n)]
    db.add(Activity(actor="Admin", text=f"Added a topic for {subject.code} Day {day.n}", kind="syllabus",
                    link=f"/admin/subjects/{subject.code}?day={day.n}"))
    db.commit()
    return redirect(request, request.headers.get("HX-Current-URL") or "/admin/syllabus",
                    toast=f"Day {day.n} topic saved. Write its cases from the subject page.")
