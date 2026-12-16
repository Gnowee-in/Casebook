"""Convert cases to and from plain dicts (for AI input, revisions and seeds)."""

from typing import Any

from casebook.models import Case, Day, Question

CASE_FIELDS = ("company", "industry", "title", "hook", "background", "source", "situation", "task", "marking_note")


def question_to_dict(q: Question) -> dict[str, Any]:
    return {
        "n": q.n,
        "text": q.text,
        "type": q.qtype,
        "marks": q.marks,
        "criteria": list(q.criteria or []),
        "suggested_answer": q.suggested_answer,
        "expected": q.expected,
    }


def case_to_dict(case: Case) -> dict[str, Any]:
    data: dict[str, Any] = {f: getattr(case, f) for f in CASE_FIELDS}
    data["questions"] = [question_to_dict(q) for q in case.questions]
    return data


def _normalise_expected(value: Any) -> dict[str, Any] | None:
    """Accept {"values": [...]}, a bare list, or None."""
    if not value:
        return None
    if isinstance(value, list):
        value = {"values": value}
    values = [v for v in value.get("values", []) if isinstance(v, dict) and v.get("value") is not None]
    return {"values": values} if values else None


def apply_case_dict(case: Case, data: dict[str, Any]) -> None:
    """Overwrite a case's fields and questions from a dict."""
    for f in CASE_FIELDS:
        if f in data and data[f] is not None:
            setattr(case, f, str(data[f]))
    if "questions" in data:
        existing = {q.n: q for q in case.questions}
        keep = []
        for i, qd in enumerate(data["questions"], start=1):
            n = int(qd.get("n") or i)
            q = existing.pop(n, None) or Question(n=n, text="")
            q.text = qd.get("text", "")
            q.qtype = "calculation" if qd.get("type") == "calculation" else "open"
            q.marks = int(qd.get("marks") or 5)
            q.criteria = [
                {k: v for k, v in c.items() if k in ("label", "marks", "kind")} for c in qd.get("criteria", [])
            ]
            q.suggested_answer = qd.get("suggested_answer", "")
            q.expected = _normalise_expected(qd.get("expected")) if q.qtype == "calculation" else None
            keep.append(q)
        case.questions = keep


def new_case(day: Day, data: dict[str, Any], *, idx: int, origin: str = "ai", status: str = "ai_draft",
             rule_set_version: int = 0) -> Case:
    case = Case(day_id=day.id, idx=idx, company="", title="", origin=origin, status=status,
                rule_set_version=rule_set_version)
    apply_case_dict(case, data)
    return case


def criteria_total(criteria: list[dict[str, Any]]) -> int:
    return sum(int(c.get("marks", 0)) for c in criteria)
