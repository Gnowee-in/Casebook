"""Case editor: edit by hand, ask the AI to change it, and turn edits into rules."""

from typing import Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from casebook.config import settings
from casebook.db import get_db
from casebook.models import Case, CaseMessage, CaseRevision, Rule, utcnow
from casebook.routers.deps import admin_router
from casebook.services.cases import (
    apply_case_dict, case_to_dict, change_summary, criteria_total, diff_cases,
)
from casebook.services.day_types import label as day_type_label
from casebook.services.rules import subject_titles
from casebook.web import render, toast_response

router = admin_router()

CRITERIA_ROWS = 4
EXPECTED_ROWS = 3


def _case(db: Session, case_id: int) -> Case:
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "That case doesn't exist.")
    return case


def scope_options(case: Case) -> list[tuple[str, str]]:
    day, subject = case.day, case.day.subject
    return [
        ("all", "All subjects"),
        (f"subject:{subject.code}", subject.label),
        (f"day_type:{day.day_type}", f"{day_type_label(day.day_type)} days only"),
    ]


def parse_scope(value: str) -> tuple[str, str | None]:
    if ":" in value:
        scope, ref = value.split(":", 1)
        if scope in ("subject", "day_type") and ref:
            return scope, ref
    return "all", None


def scope_value(rule: Rule) -> str:
    return "all" if rule.scope == "all" else f"{rule.scope}:{rule.scope_ref}"


def where(case: Case) -> str:
    return f"{case.day.subject.code} Day {case.day.n}"


def editor_context(db: Session, case: Case, **extra: Any) -> dict[str, Any]:
    day = case.day
    siblings = sorted(day.cases, key=lambda c: c.idx)
    pos = siblings.index(case)
    last_rev = db.scalar(select(CaseRevision).where(CaseRevision.case_id == case.id)
                         .order_by(CaseRevision.id.desc()).limit(1))
    changed: dict[int, str] = {}
    if last_rev and last_rev.source in ("hand", "chat"):  # a full rewrite is not an edit
        for change in diff_cases(last_rev.before, last_rev.after):
            if change["label"].startswith("Q"):
                n = int(change["label"][1:].split(" ")[0])
                changed[n] = "Changed by AI" if last_rev.source == "chat" else "Edited by you"
    messages = db.scalars(select(CaseMessage).where(CaseMessage.case_id == case.id).order_by(CaseMessage.id)).all()
    rules = {r.id: r for r in db.scalars(select(Rule).where(Rule.id.in_([m.rule_id for m in messages if m.rule_id])))}
    ctx = {
        "case": case,
        "day": day,
        "subject": day.subject,
        "pos": pos,
        "siblings": siblings,
        "prev_case": siblings[pos - 1] if pos > 0 else None,
        "next_case": siblings[pos + 1] if pos + 1 < len(siblings) else None,
        "changed": changed,
        "messages": messages,
        "rules": rules,
        "scope_options": scope_options(case),
        "scope_value": scope_value,
        "criteria_rows": CRITERIA_ROWS,
        "expected_rows": EXPECTED_ROWS,
        "day_type_label": day_type_label,
        "errors": {},
        "suggest_revision": None,
    }
    ctx.update(extra)
    ctx["d"] = extra.get("draft") or case_to_dict(case)
    return ctx


@router.get("/cases/{case_id}")
def editor(request: Request, case_id: int, db: Session = Depends(get_db)):
    case = _case(db, case_id)
    return render(request, "admin/case.html", editor_context(db, case))


def _num(value: Any) -> float | None:
    try:
        text = str(value).replace(",", "").replace("₹", "").strip()
        return float(text) if text else None
    except ValueError:
        return None


def form_to_case(form: Any, current: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    data: dict[str, Any] = {f: (form.get(f) or "").strip() for f in
                            ("company", "industry", "title", "hook", "background", "source", "situation", "task",
                             "marking_note")}
    errors: dict[str, str] = {}
    for f in ("company", "title", "situation"):
        if not data[f]:
            errors[f] = "This can't be empty."
    questions = []
    for q in current["questions"]:
        n = q["n"]
        p = f"q{n}_"
        text = (form.get(p + "text") or "").strip()
        qtype = "calculation" if form.get(p + "type") == "calculation" else "open"
        criteria = []
        for i in range(CRITERIA_ROWS):
            label = (form.get(f"{p}c{i}_label") or "").strip()
            marks = _num(form.get(f"{p}c{i}_marks"))
            if label and marks is not None:
                criteria.append({"label": label, "marks": int(marks), "kind": form.get(f"{p}c{i}_kind") or "other"})
        expected = []
        for i in range(EXPECTED_ROWS):
            label = (form.get(f"{p}e{i}_label") or "").strip()
            value = _num(form.get(f"{p}e{i}_value"))
            if value is not None:
                unit = (form.get(f"{p}e{i}_unit") or "").strip()
                tol = _num(form.get(f"{p}e{i}_tol"))
                expected.append({"label": label or "Answer", "value": int(value) if value == int(value) else value,
                                 "tolerance": tol if tol is not None else (0.5 if unit.lower() in ("rs", "₹") else 0.01),
                                 "unit": unit})
        if not text:
            errors[f"q{n}"] = "Write the question."
        elif criteria_total(criteria) != q["marks"]:
            errors[f"q{n}"] = f"The marks add up to {criteria_total(criteria)}. They must add up to {q['marks']}."
        elif qtype == "calculation" and not expected:
            errors[f"q{n}"] = "Add at least one number for the code to check, or make this an open question."
        questions.append({"n": n, "text": text, "type": qtype, "marks": q["marks"], "criteria": criteria,
                          "suggested_answer": (form.get(p + "answer") or "").strip(),
                          "expected": {"values": expected} if qtype == "calculation" and expected else None})
    data["questions"] = questions
    return data, errors


def _mark_in_review(case: Case) -> None:
    subject = case.day.subject
    if subject.status == "ready":
        subject.status = "in_review"


@router.post("/cases/{case_id}")
async def save(request: Request, case_id: int, db: Session = Depends(get_db)):
    case = _case(db, case_id)
    form = await request.form()
    before = case_to_dict(case)
    data, errors = form_to_case(form, before)
    if errors:
        # Show the admin's input back with the problems (200 so HTMX swaps it in).
        return render(request, "admin/case.html", editor_context(db, case, errors=errors, draft=data),
                      toast="Some marks don't add up. Check the highlighted questions.", toast_kind="error")
    changes = diff_cases(before, data)
    if not changes:
        return render(request, "admin/case.html", editor_context(db, case), toast="Nothing changed.")
    apply_case_dict(case, data)
    case.status = "edited"
    case.updated_at = utcnow()
    _mark_in_review(case)
    rev = CaseRevision(case_id=case.id, source="hand", before=before, after=case_to_dict(case),
                       summary=change_summary(changes))
    db.add(rev)
    db.commit()
    return render(request, "admin/case.html",
                  editor_context(db, case, suggest_revision=rev.id if settings.ai_enabled else None),
                  toast="Case saved.")


@router.post("/cases/{case_id}/revisions/{rev_id}/suggest")
async def suggest_rule(request: Request, case_id: int, rev_id: int, db: Session = Depends(get_db)):
    """Ask the AI whether a hand edit should become a rule. Opens the dialog if so."""
    from casebook.ai.graphs import rule_suggest

    case = _case(db, case_id)
    rev = db.get(CaseRevision, rev_id)
    if rev is None or rev.case_id != case.id or not settings.ai_enabled:
        return toast_response("", "success")
    changes = diff_cases(rev.before, rev.after)
    text = "\n".join(f"{c['label']}:\n- before: {c['before']}\n- after: {c['after']}" for c in changes)
    context = (f"Subject: {case.day.subject.label}\nDay {case.day.n}: {case.day.topic} "
               f"({day_type_label(case.day.day_type)} day)\nCase: {case.company}, {case.title}")
    try:
        s = await rule_suggest.run("edit", context, text)
    except Exception as exc:  # the edit is saved either way
        return toast_response(f"Saved. Couldn't suggest a rule: {exc}", "error")
    if not s["has_rule"]:
        return toast_response("This edit looks specific to this case, so there's no rule to save.", "success")
    scope, ref = s["scope"], None
    if scope == "subject":
        ref = case.day.subject.code
    elif scope == "day_type":
        ref = case.day.day_type
    first = changes[0] if changes else {"label": "", "before": "", "after": ""}
    rule = Rule(text=s["text"], kind=s["kind"], scope=scope, scope_ref=ref, source="hand_edit",
                source_label=f"Your edit · {where(case)}", case_id=case.id, status="pending",
                diff={"label": first["label"], "before": first["before"], "after": first["after"]})
    db.add(rule)
    db.commit()
    return render(request, "admin/dialogs/save_rule.html", {
        "rule": rule, "case": case, "change": first, "scope_options": scope_options(case),
        "scope_value": scope_value, "subject_titles": subject_titles(db),
    })


@router.post("/cases/{case_id}/chat")
async def chat(request: Request, case_id: int, db: Session = Depends(get_db)):
    from casebook.ai.graphs import case_edit

    case = _case(db, case_id)
    form = await request.form()
    message = (form.get("message") or "").strip()
    if not message:
        return toast_response("Write what you want changed.")
    if not settings.ai_enabled:
        return toast_response("AI is off. Add OPENAI_API_KEY and OPENAI_MODEL to .env and restart.")
    history = [{"role": m.role, "content": m.content} for m in
               db.scalars(select(CaseMessage).where(CaseMessage.case_id == case.id).order_by(CaseMessage.id))]
    before = case_to_dict(case)
    context = {"subject": case.day.subject.label, "day": case.day.n, "topic": case.day.topic,
               "day_type": case.day.day_type}
    try:
        result = await case_edit.run(before, context, history, message)
    except Exception as exc:
        return toast_response(f"The AI couldn't make that change: {str(exc)[:200]}")

    new = dict(result["case"])
    for n, q in enumerate(new["questions"], start=1):
        q["n"] = n
        q["expected"] = {"values": q["expected"]} if q.get("expected") else None
    apply_case_dict(case, new)
    after = case_to_dict(case)
    changes = diff_cases(before, after)
    db.add(CaseMessage(case_id=case.id, role="user", content=message))
    reply = CaseMessage(case_id=case.id, role="assistant", content=result["reply"])
    if changes:
        case.status = "edited"
        case.updated_at = utcnow()
        _mark_in_review(case)
        db.add(CaseRevision(case_id=case.id, source="chat", before=before, after=after,
                            summary=result.get("change_summary") or change_summary(changes)))
    s = result["rule"]
    if s.get("has_rule") and s.get("text"):
        ref = case.day.subject.code if s["scope"] == "subject" else (case.day.day_type if s["scope"] == "day_type" else None)
        rule = Rule(text=s["text"], kind=s["kind"], scope=s["scope"], scope_ref=ref, source="ai_chat",
                    source_label=f"AI chat · {where(case)}", case_id=case.id, status="pending",
                    diff={"label": "Your request", "before": "", "after": message})
        db.add(rule)
        db.flush()
        reply.rule_id = rule.id
    db.add(reply)
    db.commit()
    return render(request, "admin/case.html", editor_context(db, case),
                  toast="Case updated." if changes else None)
