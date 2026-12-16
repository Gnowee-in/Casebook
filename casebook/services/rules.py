"""AI rules: which ones apply, in what order, and rule-set versions.

When rules clash, the narrower one wins: a subject rule beats a day-type rule,
and both beat an all-subjects rule. Rules are listed narrowest first and the
prompt says so.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from casebook.models import Rule, RuleSetVersion, Subject, utcnow
from casebook.services.day_types import label as day_type_label

SCOPE_RANK = {"subject": 0, "day_type": 1, "all": 2}


def applies(rule: Rule, subject_code: str | None, day_type: str | None) -> bool:
    if rule.scope == "all":
        return True
    if rule.scope == "subject":
        return subject_code is not None and rule.scope_ref == subject_code
    if rule.scope == "day_type":
        return day_type is not None and rule.scope_ref == day_type
    return False


def rules_for(db: Session, kind: str, subject_code: str | None = None, day_type: str | None = None) -> list[Rule]:
    rules = db.scalars(
        select(Rule).where(Rule.kind == kind, Rule.status == "accepted", Rule.active.is_(True)).order_by(Rule.id)
    ).all()
    chosen = [r for r in rules if applies(r, subject_code, day_type)]
    return sorted(chosen, key=lambda r: (SCOPE_RANK.get(r.scope, 9), r.id))


def scope_text(rule: Rule, subject_titles: dict[str, str] | None = None) -> str:
    if rule.scope == "subject":
        title = (subject_titles or {}).get(rule.scope_ref or "", "")
        return f"{rule.scope_ref} {title}".strip()
    if rule.scope == "day_type":
        return f"{day_type_label(rule.scope_ref or '')} days"
    return "All subjects"


def format_rules(rules: list[Rule]) -> str:
    if not rules:
        return "(none)"
    lines = [f"{i}. [{scope_text(r)}] {r.text}" for i, r in enumerate(rules, start=1)]
    return "\n".join(lines) + "\nIf two rules conflict, follow the one listed first: it has the narrower scope."


def current_version(db: Session) -> int:
    version = db.scalar(select(RuleSetVersion).order_by(RuleSetVersion.id.desc()).limit(1))
    return version.id if version else 0


def bump_version(db: Session, note: str = "") -> RuleSetVersion:
    """Snapshot the live rules. Call after any accept, edit or switch."""
    live = db.scalars(select(Rule.id).where(Rule.status == "accepted", Rule.active.is_(True))).all()
    version = RuleSetVersion(rule_ids=list(live), note=note)
    db.add(version)
    db.flush()
    return version


def rules_added_since(db: Session, version_id: int, kind: str = "writing") -> list[Rule]:
    """Live rules that were not in the given version's snapshot."""
    old = db.get(RuleSetVersion, version_id) if version_id else None
    old_ids = set(old.rule_ids if old else [])
    live = db.scalars(
        select(Rule).where(Rule.kind == kind, Rule.status == "accepted", Rule.active.is_(True)).order_by(Rule.id)
    ).all()
    return [r for r in live if r.id not in old_ids]


def accept_rule(db: Session, rule: Rule, *, text: str | None = None, scope: str | None = None,
                scope_ref: str | None = None, kind: str | None = None) -> Rule:
    if text:
        rule.text = text.strip()
    if kind in ("writing", "marking"):
        rule.kind = kind
    if scope in SCOPE_RANK:
        rule.scope = scope
        rule.scope_ref = scope_ref if scope != "all" else None
    rule.status = "accepted"
    rule.active = True
    rule.decided_at = utcnow()
    db.flush()
    bump_version(db, f"Accepted rule {rule.id}")
    return rule


def subject_titles(db: Session) -> dict[str, str]:
    return {s.code: s.title for s in db.scalars(select(Subject))}
