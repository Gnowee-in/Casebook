"""Classify a syllabus day by its topic text."""

import re

DAY_TYPES: dict[str, str] = {
    "topic": "Topic",
    "practical": "Practical activity",
    "role_play": "Role play",
    "case_study": "Case study",
    "revision": "Revision",
    "seminar": "Seminar",
    "assessment": "Assessment",
    "mock": "Mock",
    "workshop": "Workshop",
    "gap": "Missing topic",
}

# Checked in order; the first match wins.
_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("mock", re.compile(r"\bmock\b", re.I)),
    ("workshop", re.compile(r"^\s*workshop\b", re.I)),
    ("seminar", re.compile(r"^\s*seminar\b", re.I)),
    ("assessment", re.compile(r"^\s*assessment\b", re.I)),
    ("revision", re.compile(r"^\s*revision\b", re.I)),
    ("case_study", re.compile(r"^\s*case\s+study\b", re.I)),
    ("role_play", re.compile(r"\brole[\s-]*play\b", re.I)),
    ("practical", re.compile(r"\bpractical\s+activity\b|^\s*prepare\b|\bprepare an?\b|\bdebate\b", re.I)),
]

# Day types that are not ordinary teaching topics.
SPECIAL_DAY_TYPES = {"practical", "role_play", "case_study", "revision", "seminar", "assessment", "mock", "workshop"}


def classify(topic: str | None) -> str:
    if not topic or not topic.strip():
        return "gap"
    for kind, pattern in _RULES:
        if pattern.search(topic):
            return kind
    return "topic"


def label(day_type: str) -> str:
    return DAY_TYPES.get(day_type, day_type.replace("_", " ").capitalize())
