"""Mark one submission.

load -> (mark_question per question, in parallel via Send) -> aggregate
-> feedback -> save

Code checks the numbers in calculation questions; the AI marks every other
criterion with a quote from the answer, a reason and a confidence.
"""

import difflib
import operator
import re
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, Send

from casebook.ai.llm import structured
from casebook.ai.prompts import FEEDBACK_SYSTEM, MARKER_SYSTEM
from casebook.ai.schemas import FeedbackDraft, QuestionMarking
from casebook.config import settings
from casebook.db import session_scope
from casebook.models import Submission, utcnow
from casebook.services.calc_check import check_values, checks_to_dicts, result_marks, summary
from casebook.services.pdf import split_answers
from casebook.services.rules import format_rules, rules_for


class MarkState(TypedDict, total=False):
    submission_id: int
    case: dict[str, Any]
    rules: str
    questions: list[dict[str, Any]]
    marked: Annotated[list[dict[str, Any]], operator.add]
    total: float
    feedback: str


def strip_question_echo(answer: str, question: str) -> str:
    """Drop the question text if the student left it at the top of the answer."""
    a = answer.lstrip()
    first = a.split("\n", 1)
    head = first[0]
    if difflib.SequenceMatcher(None, head.lower()[: len(question) + 15], question.lower()).ratio() > 0.8:
        return first[1].strip() if len(first) > 1 else ""
    return answer.strip()


_NO_GAPS = re.compile(r"^(none|nothing|no gaps?|n/?a|nil)\b", re.I)


def has_gaps(gaps: str) -> bool:
    """False for an empty note or one that starts with "none", "nothing" etc."""
    text = gaps.strip().strip(" .\"'")
    return bool(text) and not _NO_GAPS.match(text)


def _letters(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", text.lower())


def quote_found(evidence: str, answer: str) -> bool:
    """True when the quoted evidence comes from the answer. The AI often joins
    sentences from different places, with or without "...", and may drop a
    symbol such as ₹, so each sentence or piece is
    compared on letters and digits only, and a piece counts when at least 85%
    of it appears as one run in the answer."""
    hay = _letters(answer)
    pieces = [_letters(p) for p in re.split(r"\.\.\.|…|\n\s*\n|(?<=[.!?])\s+", evidence)]
    pieces = [p for p in pieces if len(p) >= 12] or [_letters(evidence)]
    for piece in pieces:
        if not piece or piece in hay:
            continue
        m = difflib.SequenceMatcher(None, hay, piece, autojunk=False).find_longest_match(0, len(hay), 0, len(piece))
        if m.size < 0.85 * len(piece):
            return False
    return True


def skeleton(sub: Submission) -> list[dict[str, Any]]:
    """Per-question structure with code checks done and AI marks empty.
    Used before marking and when the AI is off (the teacher marks by hand)."""
    case = sub.case
    answers = split_answers(sub.extracted_text or "", len(case.questions))
    out = []
    for q in case.questions:
        answer = strip_question_echo(answers.get(q.n, ""), q.text)
        values = (q.expected or {}).get("values", []) if q.qtype == "calculation" else []
        checks = check_values(answer, values) if values else []
        criteria = []
        for c in q.criteria:
            item = {"label": c["label"], "max": c["marks"], "kind": c.get("kind", "other"), "ai": None,
                    "marks": None, "status": None, "evidence": "", "reason": "", "confidence": None, "source": "ai"}
            if checks and c.get("kind") == "result":
                got = result_marks(checks, c["marks"])
                item.update(ai=got, marks=got, source="code", confidence=1.0,
                            status="met" if got == c["marks"] else ("partly" if got else "not_met"),
                            reason=summary(checks))
            criteria.append(item)
        out.append({"n": q.n, "text": q.text, "type": q.qtype, "max": q.marks, "answer": answer,
                    "missing": not answer, "criteria": criteria, "calc": checks_to_dicts(checks),
                    "calc_summary": summary(checks), "feedback": "", "confidence": None})
    return out


def load(state: MarkState) -> dict[str, Any]:
    with session_scope() as db:
        sub = db.get(Submission, state["submission_id"])
        case = sub.case
        day = case.day
        rules = rules_for(db, "marking", day.subject.code, day.day_type)
        info = {"company": case.company, "title": case.title, "background": case.background,
                "situation": case.situation, "subject": day.subject.label, "day": day.n, "topic": day.topic,
                "note": case.marking_note}
        questions = skeleton(sub)
        for q, model_q in zip(questions, case.questions):
            q["suggested_answer"] = model_q.suggested_answer
        sub.status = "submitted"
        sub.error = None
    return {"case": info, "rules": format_rules(rules), "questions": questions}


def fan_out(state: MarkState) -> list[Send]:
    return [Send("mark_question", {"case": state["case"], "rules": state["rules"], "q": q}) for q in state["questions"]]


async def mark_question(task: dict[str, Any]) -> dict[str, Any]:
    q = dict(task["q"])
    q["criteria"] = [dict(c) for c in q["criteria"]]
    todo = [c for c in q["criteria"] if c["source"] != "code"]
    if q["missing"]:
        for c in todo:
            c.update(ai=0.0, marks=0.0, status="not_met", reason=f"No answer found under Q{q['n']}.", confidence=1.0)
        q["feedback"] = f"Q{q['n']} was missing, so it got 0."
    elif todo:
        case = task["case"]
        crit_lines = "\n".join(f"- {c['label']} (max {c['max']})" for c in todo)
        code_done = [c for c in q["criteria"] if c["source"] == "code"]
        extra = ""
        if code_done:
            extra = (f"\nThe correct-result criterion ({code_done[0]['label']}) is already marked by code: "
                     f"{q['calc_summary']} Do not mark it. Judge the method and interpretation only.")
        user = (
            f"Subject: {case['subject']}, Day {case['day']}: {case['topic']}\n"
            f"Case: {case['company']}, {case['title']}\nBackground: {case['background']}\n"
            f"Situation: {case['situation']}\n\n"
            f"Question Q{q['n']} ({q['max']} marks): {q['text']}\n"
            f"One possible good answer (not the only one): {q.get('suggested_answer', '')}\n\n"
            f"Criteria to mark:\n{crit_lines}{extra}\n\n"
            f"Marking rules from the teacher:\n{task['rules']}\n\n"
            f"Student's answer:\n\"\"\"\n{q['answer'][:6000]}\n\"\"\""
        )
        labels = [c["label"] for c in todo]

        def check(r: QuestionMarking) -> list[str]:
            got = [c.label for c in r.criteria]
            missing = [lab for lab in labels if lab not in got]
            return [f"Return exactly these criteria: {', '.join(labels)}. Missing: {', '.join(missing)}."] if missing else []

        result = await structured(QuestionMarking, MARKER_SYSTEM, user, check=check)
        by_label = {c.label: c for c in result.criteria}
        for c in todo:
            m = by_label[c["label"]]
            marks = max(0.0, min(float(c["max"]), round(m.marks * 2) / 2))
            gaps = m.gaps.strip()
            if marks >= c["max"] and has_gaps(gaps):
                # Full marks only for a criterion with nothing left to improve.
                marks = float(c["max"]) - 0.5
            evidence = m.evidence.strip()
            confidence = max(0.0, min(1.0, m.confidence))
            # A quote that isn't in the answer can't be trusted.
            if evidence and not quote_found(evidence, q["answer"]):
                confidence = min(confidence, 0.5)
            status = "partly" if m.status == "met" and marks < c["max"] else m.status
            reason = m.reason.strip()
            if marks < c["max"] and has_gaps(gaps) and gaps.lower() not in reason.lower():
                reason = f"{reason} Missing: {gaps}".strip()
            c.update(ai=marks, marks=marks, status=status, evidence=evidence, reason=reason,
                     confidence=confidence)
        q["feedback"] = result.feedback
    confs = [c["confidence"] for c in q["criteria"] if c["confidence"] is not None]
    q["confidence"] = min(confs) if confs else 1.0
    q.pop("suggested_answer", None)
    return {"marked": [q]}


def aggregate(state: MarkState) -> dict[str, Any]:
    marked = sorted(state.get("marked", []), key=lambda q: q["n"])
    total = sum(c["marks"] or 0 for q in marked for c in q["criteria"])
    return {"questions": marked, "total": total}


async def feedback(state: MarkState) -> dict[str, Any]:
    lines = []
    for q in state["questions"]:
        got = sum(c["marks"] or 0 for c in q["criteria"])
        missed = [c["label"] for c in q["criteria"] if (c["marks"] or 0) < c["max"]]
        lines.append(f"Q{q['n']} {got:g}/{q['max']}. {q['feedback']} Missed: {', '.join(missed) or 'nothing'}.")
    user = f"Case: {state['case']['company']}, {state['case']['title']}\nTotal {state['total']:g}\n" + "\n".join(lines)
    result = await structured(FeedbackDraft, FEEDBACK_SYSTEM, user)
    return {"feedback": result.feedback}


def save(state: MarkState) -> dict[str, Any]:
    low = settings.low_confidence
    with session_scope() as db:
        sub = db.get(Submission, state["submission_id"])
        sub.per_question = state["questions"]
        sub.ai_total = state["total"]
        sub.confidence = {f"Q{q['n']}": q["confidence"] for q in state["questions"]}
        sub.flagged = any((q["confidence"] or 0) < low for q in state["questions"])
        sub.status = "flagged" if sub.flagged else "ai_marked"
        sub.ai_feedback = state.get("feedback", "")
        sub.feedback = sub.feedback or sub.ai_feedback
        sub.marked_at = utcnow()
    return {}


def build() -> StateGraph:
    g = StateGraph(MarkState)
    g.add_node("load", load)
    g.add_node("mark_question", mark_question, retry_policy=RetryPolicy(max_attempts=3))
    g.add_node("aggregate", aggregate)
    g.add_node("feedback", feedback, retry_policy=RetryPolicy(max_attempts=2))
    g.add_node("save", save)
    g.add_edge(START, "load")
    g.add_conditional_edges("load", fan_out, ["mark_question"])
    g.add_edge("mark_question", "aggregate")
    g.add_edge("aggregate", "feedback")
    g.add_edge("feedback", "save")
    g.add_edge("save", END)
    return g
