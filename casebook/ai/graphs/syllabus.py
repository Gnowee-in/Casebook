"""Syllabus upload pipeline.

read -> find_subjects -> (ai_structure if the tables gave nothing) -> days
-> assessment -> save -> cases -> END

PDF text extraction comes first. The model is only used when the table
parser finds no subjects, and it is told never to invent missing days.
"""

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy
from sqlalchemy import select

from casebook.ai.checkpoint import run_graph
from casebook.ai.graphs import casegen
from casebook.ai.llm import structured
from casebook.ai.prompts import SYLLABUS_SYSTEM
from casebook.ai.schemas import SyllabusResult
from casebook.config import settings
from casebook.db import session_scope
from casebook.jobs.worker import JobContext
from casebook.models import Activity, Course, Subject
from casebook.services.day_types import DAY_TYPES, classify
from casebook.services.day_types import label as day_type_label
from casebook.services.flags import course_warnings, subject_flags
from casebook.services.pdf import page_texts
from casebook.services.syllabus_parser import ParsedDay, ParsedSubject, ParsedSyllabus, extract, parse_rows
from casebook.services.syllabus_store import save_syllabus

STEPS = [
    ("read", "Read the PDF"),
    ("subjects", "Find subjects"),
    ("days", "Pull out day-by-day topics"),
    ("assessment", "Pull out marking schemes and day types"),
    ("cases", "Write cases"),
    ("ready", "Ready for your review"),
]


class SyllabusState(TypedDict, total=False):
    job_id: int
    path: str
    filename: str
    write_cases: str  # all | first | none
    rows: list[list[str]]
    text: str
    parsed: dict[str, Any]
    flags: dict[str, list[dict[str, Any]]]
    warnings: list[str]
    subject_ids: list[int]


def _ctx(state: SyllabusState) -> JobContext:
    return JobContext(state["job_id"], "parse_syllabus", {})


def _from_dict(data: dict[str, Any], text: str = "") -> ParsedSyllabus:
    subjects = []
    for sd in data.get("subjects", []):
        days = [ParsedDay(**d) for d in sd.get("days", [])]
        fields = {k: v for k, v in sd.items() if k != "days" and k in ParsedSubject.__dataclass_fields__}
        subjects.append(ParsedSubject(**fields, days=days))
    return ParsedSyllabus(
        course_name=data.get("course_name", ""),
        total_hours=data.get("total_hours"),
        ceus=data.get("ceus"),
        subjects=subjects,
        text=text,
    )


def read(state: SyllabusState) -> dict[str, Any]:
    rows, text = extract(state["path"])
    pages = len(page_texts(state["path"]))
    _ctx(state).detail("read", f"{pages} pages of typed text", step="subjects")
    return {"rows": rows, "text": text}


def find_subjects(state: SyllabusState) -> dict[str, Any]:
    parsed = parse_rows(state.get("rows", []), state.get("text", ""))
    if parsed.subjects:
        first, last = parsed.subjects[0], parsed.subjects[-1]
        msg = f"{len(parsed.subjects)} subjects, {first.code} {first.title} to {last.code} {last.title}"
        _ctx(state).detail("subjects", msg, step="days")
    else:
        _ctx(state).detail("subjects", "No subject tables found. Asking the AI to read the text.")
    return {"parsed": parsed.to_dict()}


def route_after_subjects(state: SyllabusState) -> str:
    if state.get("parsed", {}).get("subjects"):
        return "days"
    return "ai_structure" if settings.ai_enabled else "days"


async def ai_structure(state: SyllabusState) -> dict[str, Any]:
    result = await structured(SyllabusResult, SYLLABUS_SYSTEM, state.get("text", "")[:120_000])
    subjects = []
    for i, s in enumerate(result.subjects, start=1):
        subjects.append({
            "code": s.code, "title": s.title, "order": i, "duration_hours": s.duration_hours,
            "session_hours": 2, "ceus": s.ceus, "description": s.description,
            "learning_outcome": s.learning_outcome, "assessment_text": "",
            "assessment": [a.model_dump() for a in s.assessment], "textbook": "",
            "days": [{"n": d.n, "topic": d.topic, "day_type": classify(d.topic), "links": []} for d in s.days],
        })
    if subjects:
        first, last = subjects[0], subjects[-1]
        _ctx(state).detail("subjects", f"{len(subjects)} subjects, {first['code']} {first['title']} to "
                           f"{last['code']} {last['title']} (read by the AI)", step="days")
    return {"parsed": {"course_name": result.course_name, "total_hours": None, "ceus": None, "subjects": subjects}}


def day_spans(numbers: list[int]) -> list[str]:
    """[3, 4, 5, 9] -> ["Days 3 to 5", "Day 9"], so a long gap reads as one line."""
    spans: list[list[int]] = []
    for n in numbers:
        if spans and n == spans[-1][1] + 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return [f"Day {a}" if a == b else f"Days {a} to {b}" for a, b in spans]


def days(state: SyllabusState) -> dict[str, Any]:
    parsed = _from_dict(state.get("parsed", {}))
    if not parsed.subjects:
        raise ValueError("No subjects or day-by-day topics were found in this PDF. Check that it is the course "
                         "design document with a table per subject.")
    flags = subject_flags(parsed)
    gaps, missing_total = [], 0
    for code, fl in flags.items():
        missing = sorted(f["day_n"] for f in fl if f["kind"] == "missing_day")
        missing_total += len(missing)
        gaps += [f"{code} has no topic for {span}" for span in day_spans(missing)]
    msg = f"{parsed.days_found} of {parsed.days_expected} days found."
    if gaps:
        msg += " " + "; ".join(gaps) + ". You can add " + ("it" if missing_total == 1 else "them") + " later."
    _ctx(state).detail("days", msg, warnings=missing_total, step="assessment")
    return {"flags": flags, "warnings": course_warnings(parsed)}


def assessment(state: SyllabusState) -> dict[str, Any]:
    parsed = state.get("parsed", {})
    found = {d["day_type"] for s in parsed.get("subjects", []) for d in s.get("days", [])}
    types = [day_type_label(t).lower() for t in DAY_TYPES if t in found and t != "gap"]
    schemes = sum(1 for s in parsed.get("subjects", []) if s.get("assessment"))
    text = ", ".join(types).capitalize()
    if schemes < len(parsed.get("subjects", [])):
        text += f". {len(parsed['subjects']) - schemes} subjects have no marking scheme."
    _ctx(state).detail("assessment", text, step="cases")
    return {}


def save(state: SyllabusState) -> dict[str, Any]:
    with session_scope() as db:
        course = db.scalar(select(Course).order_by(Course.id).limit(1))
        subjects = save_syllabus(
            db, course, state["parsed"], state.get("flags", {}),
            source_path=state["path"], filename=state.get("filename"),
        )
        db.add(Activity(actor="Admin", text=f"Uploaded syllabus {state.get('filename', '')}", kind="syllabus",
                        link="/admin/syllabus"))
        return {"subject_ids": [s.id for s in subjects]}


async def cases(state: SyllabusState) -> dict[str, Any]:
    ctx = _ctx(state)
    choice = state.get("write_cases", "first")
    ids = state.get("subject_ids", [])
    if choice == "none" or not ids or not settings.ai_enabled:
        reason = "AI is off, so no cases were written." if not settings.ai_enabled and choice != "none" else "Not written yet."
        ctx.detail("cases", reason + " Use Write cases on each subject page.", step="ready")
        ctx.detail("ready", "Open each subject to review it.")
        return {}
    targets = ids if choice == "all" else ids[:1]
    with session_scope() as db:
        per_day = int(casegen.course_settings(db)["cases_per_day"])
        total = sum(casegen.cases_needed(db, d, per_day) for sid in targets for d in db.get(Subject, sid).days)
    ctx.update(total=total, done=0)
    for sid in targets:
        await run_graph(
            casegen.build(),
            {"job_id": state["job_id"], "subject_id": sid, "mode": "fill", "own_progress": False},
            f"job-{state['job_id']}-subject-{sid}",
            max_concurrency=settings.ai_concurrency,
        )
    with session_scope() as db:
        written = sum(len(d.cases) for sid in targets for d in db.get(Subject, sid).days)
    ctx.detail("cases", f"{written:,} cases written", step="ready")
    ctx.detail("ready", "Each subject appears under Subjects as soon as its cases are done.")
    return {}


def build() -> StateGraph:
    g = StateGraph(SyllabusState)
    g.add_node("read", read)
    g.add_node("find_subjects", find_subjects)
    g.add_node("ai_structure", ai_structure, retry_policy=RetryPolicy(max_attempts=2))
    g.add_node("days", days)
    g.add_node("assessment", assessment)
    g.add_node("save", save)
    g.add_node("cases", cases)
    g.add_edge(START, "read")
    g.add_edge("read", "find_subjects")
    g.add_conditional_edges("find_subjects", route_after_subjects, ["ai_structure", "days"])
    g.add_edge("ai_structure", "days")
    g.add_edge("days", "assessment")
    g.add_edge("assessment", "save")
    g.add_edge("save", "cases")
    g.add_edge("cases", END)
    return g
