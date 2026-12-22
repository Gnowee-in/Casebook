"""Case generation for one subject.

plan -> write_day (one per day, in parallel via Send) -> finish

Each write_day fills its day up to N cases in small batches, passing the
cases already written so the model picks different companies. It is
idempotent: re-running it only tops the day up, so a resumed job does not
duplicate work.
"""

import operator
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, Send
from sqlalchemy import func, select

from casebook.ai.llm import structured
from casebook.ai.prompts import CASE_WRITER_SYSTEM, DAY_TYPE_GUIDE, style_sample
from casebook.ai.schemas import CaseBatch
from casebook.db import session_scope
from casebook.jobs.worker import JobContext
from casebook.models import Case, CaseRevision, Course, Day, Submission, Subject, utcnow
from casebook.services.cases import apply_case_dict, case_to_dict, new_case
from casebook.services.day_types import label as day_type_label
from casebook.services.pdf import page_texts
from casebook.services.rules import current_version, format_rules, rules_for

BATCH_SIZE = 3
WIDE_DAY_TYPES = {"case_study", "revision", "assessment", "seminar"}

# Days are written in parallel, so they cannot see each other's choices. A
# rotating industry per case spreads companies across the subject; without it
# the model picks the same famous employer for most days.
INDUSTRIES = [
    "steel and manufacturing", "IT services", "banking", "FMCG", "retail", "automobiles",
    "healthcare", "telecom", "hospitality", "e-commerce", "pharmaceuticals", "energy",
    "aviation", "insurance", "logistics", "media", "cement and construction", "education",
]


def industry_hints(day_n: int, start_idx: int, n: int) -> list[str]:
    """Industries for the next n cases of a day: different within the day and
    shifted from day to day."""
    base = (day_n - 1) * 5 + (start_idx - 1)
    return [INDUSTRIES[(base + i) % len(INDUSTRIES)] for i in range(n)]


def subject_companies(db, subject: Subject, skip_day_id: int) -> list[str]:
    """Companies already used on the subject's other days, most used first."""
    rows = db.execute(
        select(Case.company, func.count())
        .join(Day, Day.id == Case.day_id)
        .where(Day.subject_id == subject.id, Day.id != skip_day_id)
        .group_by(func.lower(Case.company))
        .order_by(func.count().desc())
    ).all()
    return [f"{name} ({count})" for name, count in rows]


class CasegenState(TypedDict, total=False):
    job_id: int
    subject_id: int
    mode: str  # fill | ai_drafts | all
    day_ids: list[int]
    only_day_ids: list[int]
    own_progress: bool
    replace_case_id: int  # rewrite this case in place instead of adding cases
    per_day: int  # fill each day up to this many cases instead of the course setting
    done: Annotated[list[int], operator.add]


class DayTask(TypedDict, total=False):
    job_id: int
    day_id: int
    replace_case_id: int
    per_day: int


# Settings ----------------------------------------------------------------------

def course_settings(db) -> dict[str, Any]:
    course = db.scalar(select(Course).order_by(Course.id).limit(1))
    s = dict(course.settings or {}) if course else {}
    s.setdefault("cases_per_day", 10)
    s.setdefault("questions_per_case", 4)
    s.setdefault("marks_per_question", 5)
    s.setdefault("apply_rules", True)
    return s


def _style_text(settings: dict[str, Any]) -> str | None:
    path = settings.get("style_sample_path")
    if not path:
        return None
    try:
        return "\n".join(page_texts(path))
    except Exception:
        return None


def cases_needed(db, day: Day, per_day: int) -> int:
    if day.is_gap or not day.topic:
        return 0
    have = db.scalar(select(func.count()).select_from(Case).where(Case.day_id == day.id)) or 0
    return max(0, per_day - have)


# Nodes -------------------------------------------------------------------------

def plan(state: CasegenState) -> dict[str, Any]:
    mode = state.get("mode", "fill")
    with session_scope() as db:
        subject = db.get(Subject, state["subject_id"])
        per_day = int(state.get("per_day") or course_settings(db)["cases_per_day"])
        days = [d for d in subject.days if not d.is_gap and d.topic]
        if state.get("only_day_ids"):
            days = [d for d in days if d.id in set(state["only_day_ids"])]
        if mode in ("ai_drafts", "all"):
            used = set(db.scalars(select(Submission.case_id).where(Submission.day_id.in_([d.id for d in days]))))
            for day in days:
                for case in list(day.cases):
                    if case.id in used:
                        continue  # never delete a case a student has answered
                    if mode == "ai_drafts" and case.status != "ai_draft":
                        continue
                    db.delete(case)
            db.flush()
        if state.get("replace_case_id"):
            # Replacing one case: write exactly one, however full the day is.
            total, day_ids = len(days), [d.id for d in days]
        else:
            total = sum(cases_needed(db, d, per_day) for d in days)
            day_ids = [d.id for d in days if cases_needed(db, d, per_day) > 0]
        subject.generated_at = None
    if state.get("own_progress", True):
        JobContext(state["job_id"], "generate", {}).update(total=total, done=0, step="cases")
    return {"day_ids": day_ids}


def fan_out(state: CasegenState) -> list[Send] | str:
    if not state.get("day_ids"):
        return "finish"
    extra = {"replace_case_id": state["replace_case_id"]} if state.get("replace_case_id") else {}
    if state.get("per_day"):
        extra["per_day"] = state["per_day"]
    return [Send("write_day", {"job_id": state["job_id"], "day_id": d, **extra}) for d in state["day_ids"]]


async def write_day(task: DayTask) -> dict[str, Any]:
    ctx = JobContext(task["job_id"], "generate", {})
    with session_scope() as db:
        day = db.get(Day, task["day_id"])
        subject = day.subject
        cfg = course_settings(db)
        per_day = int(task.get("per_day") or cfg["cases_per_day"])
        questions = int(cfg["questions_per_case"])
        marks = int(cfg["marks_per_question"])
        rules = rules_for(db, "writing", subject.code, day.day_type) if cfg.get("apply_rules", True) else []
        rule_text = format_rules(rules)
        version = current_version(db)
        siblings = sorted(subject.days, key=lambda d: d.n)
        idx = siblings.index(day)
        neighbours = [d for d in siblings[max(0, idx - 2): idx + 3] if d.id != day.id and d.topic]
        so_far = [d for d in siblings[:idx] if d.topic and d.day_type == "topic"]
        context = {
            "subject": f"{subject.code} {subject.title}",
            "description": subject.description,
            "outcome": subject.learning_outcome,
            "day": day.n,
            "topic": day.topic,
            "day_type": day.day_type,
            "neighbours": [f"Day {d.n}: {d.topic}" for d in neighbours],
            "so_far": [f"Day {d.n}: {d.topic}" for d in so_far] if day.day_type in WIDE_DAY_TYPES else [],
        }
        style = style_sample(_style_text(cfg))
        ctx.update(message=f"Now writing {subject.code} {subject.title}, Day {day.n} · using {len(rules)} saved rules")

    written = 0
    while True:
        with session_scope() as db:
            day = db.get(Day, task["day_id"])
            if task.get("replace_case_id"):
                need = 1 - written
            else:
                need = cases_needed(db, day, per_day)
            existing = [f"{c.company} ({c.industry}): {c.title}" for c in day.cases]
            next_idx = max((c.idx for c in day.cases), default=0) + 1
            elsewhere = subject_companies(db, day.subject, day.id)
        if need <= 0:
            break
        batch = min(BATCH_SIZE, need)
        hints = industry_hints(context["day"], next_idx, batch)
        result = await structured(
            CaseBatch,
            CASE_WRITER_SYSTEM.format(questions=questions, marks=marks),
            _user_prompt(context, rule_text, style, existing, batch, questions, marks,
                         elsewhere=elsewhere, industries=hints),
            check=lambda r, n=batch, ex=existing: _check_batch(r, n, questions, marks, ex),
        )
        with session_scope() as db:
            day = db.get(Day, task["day_id"])
            for i, draft in enumerate(result.cases[:batch]):
                data = draft.model_dump()
                for n, q in enumerate(data["questions"], start=1):
                    q["n"] = n
                    q["expected"] = {"values": q["expected"]} if q["expected"] else None
                if task.get("replace_case_id"):
                    _rewrite(db, task["replace_case_id"], data, version)
                else:
                    db.add(new_case(day, data, idx=next_idx + i, rule_set_version=version))
        written += batch
        ctx.advance(batch)
    return {"done": [task["day_id"]]}


def _rewrite(db, case_id: int, data: dict[str, Any], version: int) -> None:
    """Put a new AI draft into an existing case. The case keeps its id, place
    and history; the old text is kept as a revision."""
    case = db.get(Case, case_id)
    if case is None:
        raise ValueError("The case to rewrite no longer exists.")
    before = case_to_dict(case)
    apply_case_dict(case, data)
    case.status, case.origin, case.rule_set_version = "ai_draft", "ai", version
    case.shared_at = None  # new text: the admin shares it again
    db.flush()
    db.add(CaseRevision(case_id=case.id, source="regenerate", before=before, after=case_to_dict(case),
                        summary=f"Rewritten by the AI: {before['company']} became {case.company}."))


def finish(state: CasegenState) -> dict[str, Any]:
    with session_scope() as db:
        subject = db.get(Subject, state["subject_id"])
        subject.generated_at = utcnow()
        if subject.status not in ("approved", "live"):
            subject.status = "ready"
    return {}


# Prompt helpers -------------------------------------------------------------------

def _user_prompt(ctx: dict[str, Any], rules: str, style: str, existing: list[str], n: int,
                 questions: int, marks: int, *, elsewhere: list[str] | None = None,
                 industries: list[str] | None = None) -> str:
    parts = [
        f"Subject: {ctx['subject']}",
        f"Subject description: {ctx['description'] or '(none)'}",
        f"Learning outcome: {ctx['outcome'] or '(none)'}",
        f"Day {ctx['day']} topic: {ctx['topic']}",
        f"Day type: {day_type_label(ctx['day_type'])}. {DAY_TYPE_GUIDE.get(ctx['day_type'], DAY_TYPE_GUIDE['topic'])}",
        "Neighbouring days (do not test these instead of today's topic):\n" + ("\n".join(ctx["neighbours"]) or "(none)"),
    ]
    if ctx["so_far"]:
        parts.append("Topics covered so far in this subject:\n" + "\n".join(ctx["so_far"]))
    parts += [
        f"Writing rules from the admin:\n{rules}",
        f"Cases already written for this day (use different companies and industries, same difficulty):\n"
        + ("\n".join(existing) or "(none yet)"),
        "Companies already used on other days of this subject, with how many cases each "
        "(pick a different company unless none of the others fits the topic):\n"
        + (", ".join(elsewhere or []) or "(none yet)"),
        f"House style sample (copy the layout and tone, not the content):\n{style}",
    ]
    if industries:
        listed = "; ".join(f"case {i}: {name}" for i, name in enumerate(industries, start=1))
        parts.append(f"Preferred industry for each new case ({listed}). Use a company from that industry "
                     "if one fits the topic well; otherwise pick the closest industry that does.")
    parts.append(f"Write {n} new case(s) for Day {ctx['day']}, each with {questions} questions of {marks} marks.")
    return "\n\n".join(parts)


def _check_batch(result: CaseBatch, n: int, questions: int, marks: int, existing: list[str]) -> list[str]:
    problems: list[str] = []
    if len(result.cases) < n:
        problems.append(f"Expected {n} cases, got {len(result.cases)}.")
    used = {e.split(" (")[0].strip().lower() for e in existing}
    seen: set[str] = set()
    for i, case in enumerate(result.cases, start=1):
        name = case.company.strip().lower()
        if name in used or name in seen:
            problems.append(f"Case {i} reuses the company {case.company}. Pick a different company.")
        seen.add(name)
        if len(case.questions) != questions:
            problems.append(f"Case {i} has {len(case.questions)} questions, needs {questions}.")
        for q_i, q in enumerate(case.questions, start=1):
            if q.marks != marks:
                problems.append(f"Case {i} Q{q_i} is worth {q.marks}, must be {marks}.")
            total = sum(c.marks for c in q.criteria)
            if total != q.marks:
                problems.append(f"Case {i} Q{q_i} criteria add up to {total}, must be {q.marks}.")
            if q.type == "calculation":
                if not q.expected:
                    problems.append(f"Case {i} Q{q_i} is a calculation but has no expected numbers.")
                if not any(c.kind == "result" for c in q.criteria):
                    problems.append(f"Case {i} Q{q_i} is a calculation but has no 'result' criterion.")
    return problems


def build() -> StateGraph:
    g = StateGraph(CasegenState)
    g.add_node("plan", plan)
    g.add_node("write_day", write_day, retry_policy=RetryPolicy(max_attempts=3))
    g.add_node("finish", finish)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", fan_out, ["write_day", "finish"])
    g.add_edge("write_day", "finish")
    g.add_edge("finish", END)
    return g
