"""Problems in a parsed syllabus that the admin should see and fix.

The parser never invents content. Anything odd becomes a flag instead.
"""

import re
from difflib import SequenceMatcher
from typing import Any

from casebook.services.syllabus_parser import ParsedSyllabus

DUPLICATE_RATIO = 0.9


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()


def similar(a: str, b: str) -> float:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def subject_flags(parsed: ParsedSyllabus) -> dict[str, list[dict[str, Any]]]:
    """Flags per subject code."""
    flags: dict[str, list[dict[str, Any]]] = {s.code: [] for s in parsed.subjects}

    for i, s in enumerate(parsed.subjects):
        numbers = [d.n for d in s.days]
        expected = s.expected_days
        for n in sorted(set(range(1, expected + 1)) - set(numbers)):
            flags[s.code].append({
                "kind": "missing_day",
                "day_n": n,
                "message": f"Day {n} has no topic. The syllabus jumps from Day {n - 1} to Day {n + 1}."
                if 1 < n < expected else f"Day {n} has no topic in the syllabus.",
                "action": f"Add Day {n} topic",
            })
        seen: set[int] = set()
        for n in numbers:
            if n in seen:
                flags[s.code].append({"kind": "duplicate_day", "day_n": n, "message": f"Day {n} appears twice.", "action": "Review days"})
            seen.add(n)
        extra = [n for n in numbers if n > expected]
        if extra and expected:
            flags[s.code].append({
                "kind": "extra_days",
                "message": f"{len(extra)} day(s) beyond the {expected} the subject's hours allow.",
                "action": "Review days",
            })
        for d in s.days:
            if not d.topic:
                flags[s.code].append({"kind": "empty_topic", "day_n": d.n, "message": f"Day {d.n} has an empty topic.", "action": f"Add Day {d.n} topic"})

        total = sum(int(c.get("marks", 0)) for c in s.assessment)
        if s.assessment and total != 100:
            flags[s.code].append({"kind": "assessment_total", "message": f"Assessment adds up to {total}, not 100.", "action": "Edit assessment"})
        if not s.assessment:
            flags[s.code].append({"kind": "no_assessment", "message": "No assessment scheme found.", "action": "Edit assessment"})

        for field, label in (("description", "Description"), ("learning_outcome", "Learning outcome")):
            mine = getattr(s, field)
            for other in parsed.subjects[:i]:
                if similar(mine, getattr(other, field)) >= DUPLICATE_RATIO:
                    flags[s.code].append({
                        "kind": "duplicate_text",
                        "field": field,
                        "other": other.code,
                        "message": f"{label} is the same as {other.code} {other.title}.",
                        "action": f"Edit {label.lower()}",
                    })
                    break
    return flags


def course_warnings(parsed: ParsedSyllabus) -> list[str]:
    warnings = []
    if parsed.days_found != parsed.days_expected:
        warnings.append(f"{parsed.days_found} of {parsed.days_expected} days found.")
    if parsed.total_hours and parsed.days_expected * 2 != parsed.total_hours:
        warnings.append(
            f"Subjects add up to {parsed.days_expected * 2} contact hours, the course says {parsed.total_hours}."
        )
    return warnings
