"""Marking queue and the confirm-marks screen."""

from pathlib import Path
from urllib.parse import urlencode

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casebook.config import settings
from casebook.db import get_db
from casebook.jobs.worker import enqueue
from casebook.models import Activity, Rule, Submission
from casebook.routers.admin.cases import parse_scope, scope_options, scope_value
from casebook.routers.deps import admin_router
from casebook.services import marking as mk
from casebook.services.course import current_course, subjects as all_subjects
from casebook.services.rules import accept_rule, rules_for, subject_titles
from casebook.web import redirect, render, toast_response

router = admin_router()
PAGE_SIZE = 10


def _filters(subject: str | None, day: int | None) -> dict:
    return {k: v for k, v in {"subject": subject or None, "day": day or None}.items() if v}


def _url(tab: str, subject: str | None, day: int | None, page: int = 1) -> str:
    params = {"tab": tab, **_filters(subject, day)}
    if page > 1:
        params["page"] = page
    return "/admin/marking?" + urlencode(params)


@router.get("/marking")
def queue(request: Request, tab: str = "confirm", subject: str | None = None, day: str | None = None,
          page: int = 1, subject_was: str | None = None, db: Session = Depends(get_db)):
    tab = tab if tab in mk.TABS else "confirm"
    subject = subject or None
    day = int(day) if day and day.isdigit() else None
    if subject_was is not None and (subject_was or None) != subject:
        day = None
    subjects = [s for s in all_subjects(db, current_course(db)) if s.status in ("approved", "live")]
    cur = next((s for s in subjects if s.code == subject), None)
    if subject and cur is None:
        subject = None
    days = sorted({sub.day.n for sub in db.scalars(mk.queue_query(mk.OPEN + ("confirmed",), subject))}) if subject else []
    if day and day not in days:
        day = None
    counts = {}
    for key, (_label, statuses) in mk.TABS.items():
        counts[key] = db.scalar(select(func.count()).select_from(mk.queue_query(statuses, subject, day).subquery()))
    rows = db.scalars(mk.queue_query(mk.TABS[tab][1], subject, day)).unique().all()
    pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, min(page, pages))
    shown = rows[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    high = db.scalar(select(func.count()).select_from(mk.queue_query(("ai_marked",), subject, day).subquery()))
    return render(request, "admin/marking.html", {
        "tab": tab, "tabs": mk.TABS, "counts": counts, "rows": shown, "total": len(rows), "page": page,
        "pages": pages, "subjects": subjects, "subject": subject, "day": day, "days": days, "high": high,
        "url": lambda t=tab, p=1: _url(t, subject, day, p), "confidence": mk.confidence_label,
        "start": (page - 1) * PAGE_SIZE,
    })


@router.get("/marking/confirm-high")
def confirm_high_dialog(request: Request, subject: str | None = None, day: int | None = None,
                        db: Session = Depends(get_db)):
    subs = db.scalars(mk.queue_query(("ai_marked",), subject, day)).unique().all()
    return render(request, "admin/dialogs/confirm_high.html", {"subs": subs, "subject": subject, "day": day})


@router.post("/marking/confirm-high")
async def confirm_high(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    subject, day = form.get("subject") or None, int(form.get("day") or 0) or None
    subs = db.scalars(mk.queue_query(("ai_marked",), subject, day)).unique().all()
    for sub in subs:
        mk.confirm(sub, sub.per_question, sub.feedback or sub.ai_feedback)
    if subs:
        db.add(Activity(actor="You", text=f"Confirmed {len(subs)} high-confidence answer{'s' if len(subs) != 1 else ''}",
                        kind="marking", link="/admin/marking?tab=confirmed"))
    db.commit()
    return redirect(request, _url("confirm", subject, day),
                    toast=f"Confirmed {len(subs)} answer{'s' if len(subs) != 1 else ''}. Students can see their marks.")


def _sub(db: Session, sub_id: int) -> Submission:
    sub = db.get(Submission, sub_id)
    if sub is None:
        raise HTTPException(404, "That answer doesn't exist.")
    return sub


def _position(db: Session, sub: Submission) -> tuple[int, int, int | None]:
    """(position, total, next id) of this answer in the To confirm queue."""
    ids = [s.id for s in db.scalars(mk.queue_query(mk.OPEN)).unique()]
    if sub.id in ids:
        i = ids.index(sub.id)
        rest = ids[i + 1:] + ids[:i]
        return i + 1, len(ids), (rest[0] if rest else None)
    return 0, len(ids), (ids[0] if ids else None)


def _page_ctx(db: Session, sub: Submission, questions=None, errors=None, feedback=None) -> dict:
    case = sub.case
    pos, total, next_id = _position(db, sub)
    questions = questions or mk.questions_for(sub)
    day = case.day
    return {
        "sub": sub, "case": case, "day": day, "questions": questions, "pos": pos, "queue_total": total,
        "next_id": next_id, "ai_total": mk.ai_total(questions) if sub.per_question else None,
        "your_total": sum(mk.question_total(q) or 0 for q in questions),
        "max_total": sum(q["max"] for q in questions), "errors": errors or [],
        "feedback": feedback if feedback is not None else (sub.feedback or sub.ai_feedback),
        "rules_used": rules_for(db, "marking", day.subject.code, day.day_type),
        "job": mk.active_mark_job(db, sub.id), "low": settings.low_confidence,
        "pdf_ok": bool(sub.pdf_path) and Path(sub.pdf_path).exists(),
    }


@router.get("/submissions/{sub_id}")
def submission(request: Request, sub_id: int, db: Session = Depends(get_db)):
    sub = _sub(db, sub_id)
    return render(request, "admin/submission.html", _page_ctx(db, sub))


@router.get("/submissions/{sub_id}/pdf")
def submission_pdf(sub_id: int, db: Session = Depends(get_db)):
    sub = _sub(db, sub_id)
    if not sub.pdf_path or not Path(sub.pdf_path).exists():
        raise HTTPException(404, "The PDF isn't on the server.")
    return FileResponse(sub.pdf_path, media_type="application/pdf", filename=sub.pdf_name,
                        content_disposition_type="inline")


@router.post("/submissions/{sub_id}/confirm")
async def confirm(request: Request, sub_id: int, db: Session = Depends(get_db)):
    sub = _sub(db, sub_id)
    form = dict(await request.form())
    questions, errors = mk.apply_marks(mk.questions_for(sub), form)
    feedback = (form.get("feedback") or "").strip()
    if not feedback:
        errors.append("Write some feedback for the student.")
    if errors:
        return render(request, "admin/submission.html", _page_ctx(db, sub, questions, errors, feedback))
    was_confirmed = sub.status == "confirmed"
    mk.confirm(sub, questions, feedback)
    who = sub.student.name
    db.add(Activity(actor="You", text=f"Confirmed {sub.teacher_total:g}/{sub.max_total} for {who}, "
                    f"{sub.day.subject.code} Day {sub.day.n}", kind="marking", link=f"/admin/submissions/{sub.id}"))
    db.commit()
    msg = f"Marks {'updated' if was_confirmed else 'sent'} to {who.split(' ')[0]}."
    _pos, _total, next_id = _position(db, sub)
    return redirect(request, f"/admin/submissions/{next_id}" if next_id and not was_confirmed else
                    f"/admin/submissions/{sub.id}", toast=msg)


@router.post("/submissions/{sub_id}/remark")
def remark(request: Request, sub_id: int, db: Session = Depends(get_db)):
    sub = _sub(db, sub_id)
    if not settings.ai_enabled:
        return toast_response("AI is off. Add OPENAI_API_KEY and OPENAI_MODEL to .env and restart.")
    if sub.status == "confirmed":
        return toast_response("These marks are confirmed. The student can already see them.")
    if mk.active_mark_job(db, sub.id) is None:
        sub.error = None
        sub.status = "submitted"
        db.commit()
        enqueue(db, "mark", {"submission_id": sub.id}, message="Marking again")
    return redirect(request, f"/admin/submissions/{sub.id}")


@router.post("/submissions/{sub_id}/questions/{n}/suggest")
async def suggest_rule(request: Request, sub_id: int, n: int, db: Session = Depends(get_db)):
    """The teacher changed marks on one question: ask the AI for a general marking rule."""
    from casebook.ai.graphs import rule_suggest

    sub = _sub(db, sub_id)
    form = dict(await request.form())
    questions, _errors = mk.apply_marks(mk.questions_for(sub), form)
    changes = mk.changes_text(questions, n)
    if not changes or not settings.ai_enabled:
        return render(request, "admin/partials/mark_rule.html", {"state": "none", "sub": sub, "n": n})
    try:
        s = await rule_suggest.run("mark", mk.case_context(sub.case), changes)
    except Exception as exc:
        return render(request, "admin/partials/mark_rule.html", {"state": "error", "sub": sub, "n": n,
                                                                  "message": str(exc)[:200]})
    if not s["has_rule"]:
        return render(request, "admin/partials/mark_rule.html", {"state": "none", "sub": sub, "n": n})
    case = sub.case
    scope, ref = s["scope"], None
    if scope == "subject":
        ref = case.day.subject.code
    elif scope == "day_type":
        ref = case.day.day_type
    q = next(q for q in questions if q["n"] == n)
    rule = Rule(text=s["text"], kind="marking", scope=scope, scope_ref=ref, source="mark_change",
                source_label=f"Your mark change · {case.day.subject.code} Day {case.day.n} Q{n}",
                case_id=case.id, submission_id=sub.id, status="pending",
                diff={"label": f"Q{n} marks", "before": f"AI gave {mk.question_total(q, 'ai') or 0:g}/{q['max']}",
                      "after": f"You gave {mk.question_total(q) or 0:g}/{q['max']}"})
    db.add(rule)
    db.commit()
    return render(request, "admin/partials/mark_rule.html", {
        "state": "suggest", "sub": sub, "n": n, "rule": rule, "scope_options": scope_options(case),
        "scope_value": scope_value, "subject_titles": subject_titles(db)})


@router.post("/submissions/{sub_id}/rules/{rule_id}")
async def decide_rule(request: Request, sub_id: int, rule_id: int, db: Session = Depends(get_db)):
    rule = db.get(Rule, rule_id)
    if rule is None or rule.submission_id != sub_id:
        raise HTTPException(404, "That suggestion is gone.")
    form = await request.form()
    if form.get("decision") == "save":
        scope, ref = parse_scope(form.get(f"scope_{rule.id}") or "all")
        accept_rule(db, rule, text=form.get(f"text_{rule.id}"), scope=scope, scope_ref=ref, kind="marking")
        db.add(Activity(actor="You", text=f"Saved a marking rule: {rule.text[:80]}", kind="rules", link="/admin/rules"))
        db.commit()
        return render(request, "admin/partials/mark_rule.html", {"state": "saved", "n": 0, "sub": rule.submission})
    rule.status = "discarded"
    db.commit()
    return render(request, "admin/partials/mark_rule.html", {"state": "dismissed", "n": 0, "sub": rule.submission})

