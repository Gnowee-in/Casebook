"""AI rules: suggested rules to accept or dismiss, and the live writing and
marking rule lists."""

from fastapi import Depends, Form, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from casebook.db import get_db
from casebook.models import Activity, Rule, utcnow
from casebook.routers.admin.cases import parse_scope, scope_options, scope_value
from casebook.routers.deps import admin_router
from casebook.services.course import current_course, subjects as course_subjects
from casebook.services.day_types import DAY_TYPES
from casebook.services.rules import accept_rule, bump_version, scope_text, subject_titles
from casebook.web import redirect, render

router = admin_router()


def _rule(db: Session, rule_id: int) -> Rule:
    rule = db.get(Rule, rule_id)
    if rule is None:
        raise HTTPException(404, "That rule no longer exists.")
    return rule


def all_scope_options(db: Session) -> list[tuple[str, str]]:
    opts = [("all", "All subjects")]
    opts += [(f"subject:{s.code}", s.label) for s in course_subjects(db, current_course(db))]
    opts += [(f"day_type:{k}", f"{v} days") for k, v in DAY_TYPES.items() if k not in ("topic", "gap")]
    opts.append(("day_type:topic", "Topic days"))
    return opts


def options_for(db: Session, rule: Rule) -> list[tuple[str, str]]:
    from casebook.models import Case

    case = db.get(Case, rule.case_id) if rule.case_id else None
    opts = scope_options(case) if case else all_scope_options(db)
    if scope_value(rule) not in {v for v, _ in opts}:
        opts.append((scope_value(rule), scope_text(rule, subject_titles(db))))
    return opts


def _card(request: Request, db: Session, rule: Rule, toast: str | None = None):
    return render(request, "admin/partials/rule_card.html", {
        "r": rule, "scope_options": options_for(db, rule), "scope_value": scope_value}, toast=toast)


@router.get("/rules")
def page(request: Request, db: Session = Depends(get_db)):
    rules = db.scalars(select(Rule).where(Rule.status != "discarded").order_by(Rule.id)).all()
    titles = subject_titles(db)
    pending = [r for r in rules if r.status == "pending"]
    writing = [r for r in rules if r.status == "accepted" and r.kind == "writing"]
    marking = [r for r in rules if r.status == "accepted" and r.kind == "marking"]
    return render(request, "admin/rules.html", {
        "pending": pending, "writing": writing, "marking": marking,
        "scope_label": lambda r: scope_text(r, titles), "options_for": lambda r: options_for(db, r),
        "scope_value": scope_value,
    })


@router.post("/rules/{rule_id}/accept")
def accept(request: Request, rule_id: int, scope: str = Form("all"), text: str = Form(""),
           kind: str = Form(""), close: str = Form(""), db: Session = Depends(get_db)):
    rule = _rule(db, rule_id)
    sc, ref = parse_scope(scope)
    accept_rule(db, rule, text=text or None, scope=sc, scope_ref=ref, kind=kind or None)
    db.add(Activity(actor="Admin", text=f"Saved a {rule.kind} rule: {rule.text}", kind="rule", link="/admin/rules"))
    db.commit()
    msg = "Rule saved. It's used from the next " + ("case written." if rule.kind == "writing" else "answer marked.")
    if close or request.headers.get("HX-Target") in (None, "modal"):
        return redirect(request, request.headers.get("HX-Current-URL") or "/admin/rules", toast=msg)
    return _card(request, db, rule, toast=msg)


@router.post("/rules/{rule_id}/discard")
def discard(request: Request, rule_id: int, close: str = Form(""), db: Session = Depends(get_db)):
    rule = _rule(db, rule_id)
    rule.status = "discarded"
    rule.decided_at = utcnow()
    db.commit()
    if close or request.headers.get("HX-Target") in (None, "modal"):
        return redirect(request, request.headers.get("HX-Current-URL") or "/admin/rules")
    return _card(request, db, rule)


@router.post("/rules/{rule_id}/toggle")
def toggle(request: Request, rule_id: int, db: Session = Depends(get_db)):
    rule = _rule(db, rule_id)
    rule.active = not rule.active
    bump_version(db, f"{'Turned on' if rule.active else 'Turned off'} rule {rule.id}")
    db.commit()
    return render(request, "admin/partials/rule_switch.html", {"r": rule},
                  toast="Rule on." if rule.active else "Rule off. It won't be used until you turn it on.")


@router.get("/rules/new")
def new_dialog(request: Request, kind: str = "writing", db: Session = Depends(get_db)):
    return render(request, "admin/dialogs/rule_form.html", {
        "rule": None, "kind": kind, "scope_options": all_scope_options(db), "current_scope": "all"})


@router.get("/rules/{rule_id}/edit")
def edit_dialog(request: Request, rule_id: int, db: Session = Depends(get_db)):
    rule = _rule(db, rule_id)
    return render(request, "admin/dialogs/rule_form.html", {
        "rule": rule, "kind": rule.kind, "scope_options": all_scope_options(db), "current_scope": scope_value(rule)})


@router.post("/rules")
def create(request: Request, text: str = Form(...), kind: str = Form("writing"), scope: str = Form("all"),
           db: Session = Depends(get_db)):
    text = " ".join(text.split())
    if len(text) < 5:
        raise HTTPException(422, "Write the rule as one clear sentence.")
    sc, ref = parse_scope(scope)
    rule = Rule(text=text, kind=kind if kind in ("writing", "marking") else "writing", scope=sc, scope_ref=ref,
                source="manual", source_label="Written by you", status="pending")
    db.add(rule)
    db.flush()
    accept_rule(db, rule)
    db.commit()
    return redirect(request, "/admin/rules", toast="Rule added.")


@router.post("/rules/{rule_id}")
def update(request: Request, rule_id: int, text: str = Form(...), kind: str = Form("writing"),
           scope: str = Form("all"), db: Session = Depends(get_db)):
    rule = _rule(db, rule_id)
    sc, ref = parse_scope(scope)
    rule.text = " ".join(text.split()) or rule.text
    rule.kind = kind if kind in ("writing", "marking") else rule.kind
    rule.scope, rule.scope_ref = sc, ref
    bump_version(db, f"Edited rule {rule.id}")
    db.commit()
    return redirect(request, "/admin/rules", toast="Rule updated.")


@router.post("/rules/{rule_id}/delete")
def delete(request: Request, rule_id: int, db: Session = Depends(get_db)):
    rule = _rule(db, rule_id)
    db.delete(rule)
    bump_version(db, f"Deleted rule {rule_id}")
    db.commit()
    return redirect(request, "/admin/rules", toast="Rule deleted.")
