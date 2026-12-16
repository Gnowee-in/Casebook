"""Check calculation answers in code: find the expected numbers in the text.

Handles ₹ / Rs / INR, Indian and Western digit grouping (1,50,000 and
150,000), decimals, percentages, and lakh / crore / thousand words.
"""

import re
from dataclasses import asdict, dataclass
from typing import Any

MULTIPLIERS = {"lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000, "crore": 10_000_000,
               "crores": 10_000_000, "cr": 10_000_000, "thousand": 1_000, "k": 1_000, "million": 1_000_000,
               "mn": 1_000_000}

NUMBER_RE = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"  # 1,50,000 / 8,900 / 89 / 0.5
    r"(?:\s*(lakhs?|lacs?|crores?|cr|thousand|million|mn|k)\b)?",
    re.IGNORECASE,
)


def find_numbers(text: str) -> list[float]:
    out: list[float] = []
    for m in NUMBER_RE.finditer(text or ""):
        raw, word = m.group(1), (m.group(2) or "").lower()
        try:
            value = float(raw.replace(",", ""))
        except ValueError:
            continue
        if word:
            value *= MULTIPLIERS[word]
        out.append(value)
    return out


@dataclass
class ValueCheck:
    label: str
    expected: float
    unit: str
    found: bool
    closest: float | None


def check_values(text: str, expected: list[dict[str, Any]]) -> list[ValueCheck]:
    numbers = find_numbers(text)
    checks = []
    for e in expected:
        target = float(e["value"])
        tol = float(e.get("tolerance") if e.get("tolerance") is not None else 0.01)
        # Rupee amounts may be written to the nearest rupee.
        tol = max(tol, 0.005 * abs(target) if abs(target) >= 1000 else tol)
        closest = min(numbers, key=lambda n: abs(n - target)) if numbers else None
        found = closest is not None and abs(closest - target) <= tol
        checks.append(ValueCheck(label=e.get("label", ""), expected=target, unit=e.get("unit", ""), found=found,
                                 closest=closest))
    return checks


def result_marks(checks: list[ValueCheck], max_marks: float) -> float:
    """Full marks when every number is found, a share (to the nearest half) for some."""
    if not checks:
        return 0.0
    share = sum(1 for c in checks if c.found) / len(checks)
    return round(max_marks * share * 2) / 2


def checks_to_dicts(checks: list[ValueCheck]) -> list[dict[str, Any]]:
    return [asdict(c) for c in checks]


def summary(checks: list[ValueCheck]) -> str:
    from casebook.web import fmt_value

    if not checks:
        return ""
    names = " and ".join(fmt_value({"value": int(c.expected) if c.expected == int(c.expected) else c.expected,
                                    "unit": c.unit}) for c in checks)
    hit = sum(1 for c in checks if c.found)
    if hit == len(checks):
        state = "both found" if len(checks) == 2 else ("found" if len(checks) == 1 else "all found")
    elif hit == 0:
        state = "not found"
    else:
        state = f"{hit} of {len(checks)} found"
    return f"Checked in code: expected {names}, {state}."
