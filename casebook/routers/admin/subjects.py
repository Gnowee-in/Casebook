"""Subject review page: pick a subject and day, read every case, write,
regenerate and share with students."""

from collections import Counter
from urllib.parse import urlencode

from fastapi import Depends, Form, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casebook.config import settings
from casebook.db import get_db
from casebook.jobs.worker import enqueue
from casebook.models import Activity, Case, Job, RuleSetVersion, Submission, Subject, utcnow
from casebook.routers.deps import admin_router
from casebook.services.course import course_settings, current_course, subjects as course_subjects
from casebook.services.day_types import label as day_type_label
from casebook.services.rules import rules_added_since, rules_for
from casebook.web import redirect, render, toast_response

router = admin_router()

WIDE_TYPES = {"case_study": "case study", "seminar": "seminar", "assessment": "assessment", "revision": "revision",
              "practical": "practical", "role_play": "role play", "mock": "mock", "workshop": "workshop"}


def _subject(db: Session, code: str) -> Subject:
    course = current_course(db)
    subject = db.scalar(select(Subject).where(Subject.course_id == course.id, Subject.code == code))
    if subject is None:
        raise HTTPException(404, "That subject doesn't exist.")
    return subject


def subject_url(code: str, day: int | None = None, case: int | None = None) -> str:
    params = {k: v for k, v in (("day", day), ("case", case)) if v}
    return f"/admin/subjects/{code}" + (f"?{urlencode(params)}" if params else "")


def active_job_for(db: Session, subject_id: int) -> Job | None:
    jobs = db.scalars(select(Job).where(Job.kind.in_(["generate", "regenerate_case"]),
                                        Job.status.in_(["queued", "running"])).order_by(Job.id.desc())).all()
    return next((j for j in jobs if int(j.payload.get("subject_id", 0)) == subject_id), None)


def s_is_shared(subject: Subject) -> bool:
    return subject.status in ("approved", "live")


def subject_summary(db: Session, subject: Subject) -> dict:
    cases = [c for d in subject.days for c in d.cases]
    edited = sum(1 for c in cases if c.status == "edited" and c.origin == "ai")
    versions = {c.rule_set_version for c in cases if c.origin == "ai" and c.rule_set_version}
    rules_used = 0
    if versions:
        v = db.get(RuleSetVersion, max(versions))
        rules_used = len(v.rule_ids) if v else 0
    special = Counter(d.day_type for d in subject.days if d.day_type in WIDE_TYPES)
    return {
        "days": sum(1 for d in subject.days if not d.is_gap),
        "cases": len(cases),
        "edited": edited,
        "drafts": sum(1 for c in cases if c.status == "ai_draft"),
        "unshared": sum(1 for c in cases if c.shared_at is None),
        "shared": s_is_shared(subject),
        "rules_used": rules_used,
        "special": ", ".join(f"{n} {WIDE_TYPES[t]}" for t, n in special.items()),
        "max_version": max(versions) if versions else 0,
    }


@router.get("/subjects")
def subjects_home(request: Request, db: Session = Depends(get_db)):
    course = current_course(db)
    subjects = course_subjects(db, course)
    if not subjects:
        return redirect(request, "/admin/syllabus")
    pick = next((s for s in subjects if s.status == "in_review"), None) \
        or next((s for s in subjects if s.status == "ready" and any(d.cases for d in s.days)), None) \
        or (course.current_day.subject if course.current_day else subjects[0])
    return redirect(request, subject_url(pick.code))


@router.get("/subjects/{code}")
def subject_page(request: Request, code: str, day: int | None = None, case: int | None = None,
                 subject: str | None = None, day_was: int | None = None, db: Session = Depends(get_db)):
    # The filter form sends subject/day/case together; work out what changed.
    if subject and subject != code:
        code, day, case = subject, None, None
    elif day_was is not None and day != day_was:
        case = None
    s = _subject(db, code)
    course = current_course(db)
    cfg = course_settings(course)
    days = sorted(s.days, key=lambda d: d.n)
    if not days:
        raise HTTPException(404, "This subject has no days.")
    current_day = course.current_day if course.current_day and course.current_day.subject_id == s.id else None
    if day is None:
        first_with_cases = next((d for d in days if d.cases), None)
        cur_day = current_day or first_with_cases or days[0]
    else:
        cur_day = next((d for d in days if d.n == day), days[0])
    cases = sorted(cur_day.cases, key=lambda c: c.idx)
    cur_case = None
    if cases:
        cur_case = next((c for c in cases if c.idx == case), cases[0])

    edited_days = {d.id for d in days if any(c.status == "edited" and c.origin == "ai" for c in d.cases)}
    marking_rules = rules_for(db, "marking", s.code, cur_day.day_type)
    summary = subject_summary(db, s)
    job = active_job_for(db, s.id)
    response = render(request, "admin/subject.html", {
        "subject": s,
        "subjects": course_subjects(db, course),
        "days": days,
        "day": cur_day,
        "cases": cases,
        "case": cur_case,
        "edited_days": edited_days,
        "current_day": current_day,
        "today_id": course.current_day_id,
        "summary": summary,
        "cfg": cfg,
        "marking_rules": marking_rules,
        "job": job,
        "day_type_label": day_type_label,
        "url": subject_url,
    })
    if request.headers.get("HX-Request") and not request.headers.get("HX-Boosted"):
        response.headers["HX-Push-Url"] = subject_url(s.code, cur_day.n, cur_case.idx if cur_case else None)
    return response


# Writing and regenerating ---------------------------------------------------------

def _no_ai(request: Request):
    return toast_response("AI is off. Add OPENAI_API_KEY and OPENAI_MODEL to .env and restart.")


MAX_PER_DAY = 100


def _writable_days(s: Subject) -> list:
    return [d for d in sorted(s.days, key=lambda d: d.n) if not d.is_gap and d.topic]


@router.get("/write")
def write_dialog(request: Request, subject: str | None = None, day: int | None = None, day_from: int | None = None,
                 day_to: int | None = None, per_day: int | None = None, db: Session = Depends(get_db)):
    """Pick a subject, a range of days and how many cases to write."""
    course = current_course(db)
    subjects = [x for x in course_subjects(db, course) if _writable_days(x)]
    if not subjects:
        raise HTTPException(404, "There are no days to write cases for yet. Upload the syllabus first.")
    s = next((x for x in subjects if x.code == subject), None) or subjects[0]
    days = _writable_days(s)
    start = next((d for d in days if d.n == day), None) if day else None
    if start is None:
        start = next((d for d in days if not d.cases), days[0])
    i = days.index(start)
    end = start if day else days[min(i + 4, len(days) - 1)]
    lo, hi = sorted((day_from or start.n, day_to or (day_from or end.n)))
    per_day = max(1, min(MAX_PER_DAY, per_day or int(course_settings(course)["cases_per_day"])))
    chosen = [d for d in days if lo <= d.n <= hi]
    return render(request, "admin/dialogs/write.html", {
        "subjects": subjects, "subject": s, "days": days, "day_from": lo, "day_to": hi,
        "per_day": per_day, "max_per_day": MAX_PER_DAY, "busy": active_job_for(db, s.id) is not None,
        "chosen": len(chosen), "new_cases": sum(max(0, per_day - len(d.cases)) for d in chosen),
        "full": sum(1 for d in chosen if len(d.cases) >= per_day),
    })


@router.post("/subjects/{code}/generate")
def generate(request: Request, code: str, mode: str = Form("fill"), day: int | None = Form(None),
             day_from: int | None = Form(None), day_to: int | None = Form(None),
             per_day: int | None = Form(None), db: Session = Depends(get_db)):
    if not settings.ai_enabled:
        return _no_ai(request)
    s = _subject(db, code)
    if active_job_for(db, s.id):
        return redirect(request, subject_url(s.code, day or day_from), toast="Cases are already being written for this subject.")
    if mode not in ("fill", "ai_drafts", "all"):
        mode = "fill"
    if per_day is not None and not 1 <= per_day <= MAX_PER_DAY:
        return toast_response(f"Cases per day must be between 1 and {MAX_PER_DAY}.")
    if day is not None:
        day_from = day_to = day
    if day_from is not None:
        lo, hi = sorted((day_from, day_to if day_to is not None else day_from))
        day_ids = [d.id for d in s.days if lo <= d.n <= hi and not d.is_gap]
        if not day_ids:
            return toast_response("Those days have no topics to write cases for.")
        label = f"{s.code} Day {lo}" if lo == hi else f"{s.code} Days {lo} to {hi}"
        first_day = lo
    else:
        day_ids, label, first_day = [], s.label, None
    payload = {"subject_id": s.id, "mode": mode, "day_ids": day_ids}
    if per_day:
        payload["per_day"] = per_day
    job = enqueue(db, "generate", payload, message=f"Starting {label}")
    job.progress = {**job.progress, "title": "Rewriting cases" if mode != "fill" else f"Writing cases for {label}"}
    db.commit()
    return redirect(request, subject_url(s.code, first_day), toast="Started. You can leave this page.")


@router.post("/cases/{case_id}/regenerate")
def regenerate_case(request: Request, case_id: int, db: Session = Depends(get_db)):
    if not settings.ai_enabled:
        return _no_ai(request)
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "That case doesn't exist.")
    if db.scalar(select(func.count()).select_from(Submission).where(Submission.case_id == case.id)):
        raise HTTPException(409, "Students have answered this case, so it can't be replaced. Edit it instead.")
    day = case.day
    job = enqueue(db, "regenerate_case", {"subject_id": day.subject_id, "day_id": day.id, "case_id": case.id,
                                          "idx": case.idx}, message="Rewriting one case")
    job.progress = {**job.progress, "title": f"Rewriting case {case.idx}"}
    db.commit()
    return redirect(request, subject_url(day.subject.code, day.n, case.idx), toast="Rewriting this case.")


@router.get("/subjects/{code}/regenerate")
def regenerate_dialog(request: Request, code: str, db: Session = Depends(get_db)):
    s = _subject(db, code)
    summary = subject_summary(db, s)
    new_rules = rules_added_since(db, summary["max_version"]) if summary["max_version"] else []
    return render(request, "admin/dialogs/regenerate.html", {"subject": s, "summary": summary, "new_rules": new_rules})


@router.get("/subjects/{code}/approve")
def approve_dialog(request: Request, code: str, db: Session = Depends(get_db)):
    s = _subject(db, code)
    return render(request, "admin/dialogs/approve.html", {"subject": s, "summary": subject_summary(db, s)})


@router.post("/subjects/{code}/approve")
def approve(request: Request, code: str, db: Session = Depends(get_db)):
    s = _subject(db, code)
    summary = subject_summary(db, s)
    if summary["cases"] == 0:
        raise HTTPException(409, "Write cases for this subject before sharing it.")
    now = utcnow()
    new = [c for d in s.days for c in d.cases if c.shared_at is None]
    for c in new:
        c.shared_at = now
    if summary["shared"]:
        text = f"Shared {len(new)} new {'case' if len(new) == 1 else 'cases'} in {s.label} with students"
        toast = f"{len(new)} new {'case' if len(new) == 1 else 'cases'} shared with students."
    else:
        s.status = "approved"
        s.approved_at = now
        text = f"Shared {s.label} with students ({summary['days']} days)"
        toast = f"{s.code} shared with students. They see each day when the class reaches it."
    db.add(Activity(actor="Admin", text=text, kind="approve", link=subject_url(s.code)))
    db.commit()
    return redirect(request, request.headers.get("HX-Current-URL") or subject_url(s.code), toast=toast)
