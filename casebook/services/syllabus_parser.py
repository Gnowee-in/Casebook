"""Read a Form 2B course design PDF into subjects and days, without AI.

pdfplumber's table extraction keeps each "Day N | topic" row together, which
plain text does not (multi-line topics wrap around the "Day N" label). Subject
headings are taken from the table when present and from the page text
otherwise, because some headings sit outside the table grid.
"""

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pdfplumber

from casebook.services.day_types import classify

HEADING_RE = re.compile(r"^\s*(\d+\.\d+)\.?\s+([A-Z].+?)\s*$", re.M)
DAY_RE = re.compile(r"^\s*day\s*(\d+)\s*$", re.I)
URL_RE = re.compile(r"https?://\S+")
MARKS_RE = re.compile(r"(?:\d+\.\s*)?(?:[A-Za-z]+\s*\((\d+)\)\s*)?([A-Za-z][A-Za-z /&-]*?)\s*\((\d+)\s*Marks?\)", re.I)


@dataclass
class ParsedDay:
    n: int
    topic: str
    day_type: str
    links: list[str] = field(default_factory=list)


@dataclass
class ParsedSubject:
    code: str
    title: str
    order: int
    duration_hours: int | None = None
    session_hours: int = 2
    ceus: float | None = None
    description: str = ""
    learning_outcome: str = ""
    assessment_text: str = ""
    assessment: list[dict[str, Any]] = field(default_factory=list)
    textbook: str = ""
    days: list[ParsedDay] = field(default_factory=list)

    @property
    def expected_days(self) -> int:
        if self.duration_hours and self.session_hours:
            return self.duration_hours // self.session_hours
        return max((d.n for d in self.days), default=0)


@dataclass
class ParsedSyllabus:
    course_name: str = ""
    total_hours: int | None = None
    ceus: float | None = None
    subjects: list[ParsedSubject] = field(default_factory=list)
    text: str = ""

    @property
    def days_found(self) -> int:
        return sum(len(s.days) for s in self.subjects)

    @property
    def days_expected(self) -> int:
        return sum(s.expected_days for s in self.subjects)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("text", None)
        return data


# Text cleaning -------------------------------------------------------------

def clean_block(value: str) -> str:
    """Join wrapped cell lines into one paragraph."""
    lines = [ln.strip() for ln in value.splitlines() if ln.strip()]
    out = ""
    for ln in lines:
        if not out:
            out = ln
        elif out.endswith("-") and ln[:1].islower():
            out += ln  # "non-" + "monetary"
        else:
            out += " " + ln
    return re.sub(r"\s+", " ", out).strip()


def clean_topic(value: str) -> tuple[str, list[str]]:
    links = URL_RE.findall(value)
    text = URL_RE.sub("", value)
    text = clean_block(text)
    text = re.sub(r"\s+([:,;.])", r"\1", text)
    text = text.strip(" :;-–")
    return text, links


def parse_assessment(text: str) -> list[dict[str, Any]]:
    """Turn the assessment cell into components with marks."""
    parts: list[dict[str, Any]] = []
    for m in MARKS_RE.finditer(text):
        count, name, marks = m.group(1), m.group(2).strip(), int(m.group(3))
        name = re.sub(r"\s+", " ", name)
        label = name
        if count and int(count) > 1:
            label = f"{count} {name.lower()}s"
        parts.append({"component": label, "marks": marks})
    if re.search(r"attendance", text, re.I):
        bands = [int(x) for x in re.findall(r":\s*0?(\d+)\s*Marks", text, re.I)]
        parts.append({"component": "Attendance", "marks": max(bands) if bands else 5})
    return parts


# Extraction ----------------------------------------------------------------

def extract(path: str | Path) -> tuple[list[list[str]], str]:
    rows: list[list[str]] = []
    texts: list[str] = []
    with pdfplumber.open(str(path)) as pdf:
        for page in pdf.pages:
            texts.append(page.extract_text() or "")
            for table in page.extract_tables():
                for row in table:
                    cells = [(c or "").strip() for c in row]
                    if any(cells):
                        rows.append(cells)
    return rows, "\n".join(texts)


def _key_value(cells: list[str]) -> tuple[str, str]:
    key = cells[0] if cells else ""
    rest = [c for c in cells[1:] if c]
    return key, "\n".join(rest)


def parse_rows(rows: list[list[str]], text: str) -> ParsedSyllabus:
    result = ParsedSyllabus(text=text)
    text_headings = [(m.group(1), clean_block(m.group(2))) for m in HEADING_RE.finditer(text)]
    # Only subject codes like 2.1, 2.10 (skip "1. Course Details" style lines).
    text_headings = [(c, t) for c, t in text_headings if not t.lower().startswith(("course details", "subject details"))]

    current: ParsedSubject | None = None
    pending_heading: tuple[str, str] | None = None
    last_field: str | None = None
    block_index = -1

    def start_subject() -> ParsedSubject:
        nonlocal block_index, pending_heading
        block_index += 1
        if pending_heading:
            code, title = pending_heading
        elif block_index < len(text_headings):
            code, title = text_headings[block_index]
        else:
            code, title = f"?.{block_index + 1}", f"Subject {block_index + 1}"
        pending_heading = None
        subject = ParsedSubject(code=code, title=title, order=len(result.subjects) + 1)
        result.subjects.append(subject)
        return subject

    for cells in rows:
        key, value = _key_value(cells)
        key_flat = clean_block(key)

        heading = HEADING_RE.match(key_flat)
        if heading and not DAY_RE.match(key_flat):
            pending_heading = (heading.group(1), clean_block(heading.group(2)))
            continue

        if key_flat.lower().startswith("subject duration"):
            current = start_subject()
            current.duration_hours = _int(value)
            last_field = None
            continue

        day = DAY_RE.match(key_flat)
        if day and current is not None:
            topic, links = clean_topic(value)
            current.days.append(ParsedDay(n=int(day.group(1)), topic=topic, day_type=classify(topic), links=links))
            last_field = None
            continue

        if current is None:
            low = key_flat.lower()
            if low == "course":
                result.course_name = clean_block(value)
            elif low.startswith("total course contact hours"):
                result.total_hours = _int(value)
            elif low.startswith("ceus awarded"):
                result.ceus = _float(value)
            continue

        low = key_flat.lower()
        if not key_flat and value and last_field:
            # Continuation row: the cell spilled onto the next page.
            if last_field in ("description", "learning_outcome"):
                setattr(current, last_field, clean_block(getattr(current, last_field) + "\n" + value))
            elif last_field == "assessment_text":
                current.assessment_text += "\n" + value
                current.assessment = parse_assessment(current.assessment_text)
            continue
        if low.startswith("duration of each session"):
            current.session_hours = _int(value) or 2
        elif low.startswith("ceus awarded"):
            current.ceus = _float(value)
        elif low.startswith("brief description"):
            current.description = clean_block(value)
            last_field = "description"
            continue
        elif low.startswith("learning outcome"):
            current.learning_outcome = clean_block(value)
            last_field = "learning_outcome"
            continue
        elif low.startswith("assessment method"):
            current.assessment_text = value
            current.assessment = parse_assessment(value)
            last_field = "assessment_text"
            continue
        elif low.startswith("textbook"):
            current.textbook = clean_block(value)
        last_field = None

    for subject in result.subjects:
        subject.days.sort(key=lambda d: d.n)
    return result


def parse_syllabus(path: str | Path) -> ParsedSyllabus:
    rows, text = extract(path)
    return parse_rows(rows, text)


def _int(value: str) -> int | None:
    m = re.search(r"\d+", value or "")
    return int(m.group()) if m else None


def _float(value: str) -> float | None:
    m = re.search(r"\d+(?:\.\d+)?", value or "")
    return float(m.group()) if m else None
