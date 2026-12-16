"""Ask AI about one case: apply the admin's request and maybe suggest a rule.

load -> edit -> END. Chat history comes from the case_messages table, so the
conversation survives restarts without a checkpointer.
"""

import json
from typing import Any, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from casebook.ai.llm import structured
from casebook.ai.prompts import CASE_EDIT_SYSTEM
from casebook.ai.schemas import CaseEditResult
from casebook.services.day_types import label as day_type_label


class CaseEditState(TypedDict, total=False):
    case: dict[str, Any]
    context: dict[str, Any]
    history: list[dict[str, str]]
    request: str
    result: dict[str, Any]


def _check(original: dict[str, Any]):
    def check(r: CaseEditResult) -> list[str]:
        problems = []
        if len(r.case.questions) != len(original["questions"]):
            problems.append(f"Keep exactly {len(original['questions'])} questions.")
        for i, (q, old) in enumerate(zip(r.case.questions, original["questions"]), start=1):
            if q.marks != old["marks"]:
                problems.append(f"Q{i} must stay worth {old['marks']} marks.")
            if sum(c.marks for c in q.criteria) != q.marks:
                problems.append(f"Q{i} criteria must add up to {q.marks}.")
            if q.type == "calculation" and not q.expected:
                problems.append(f"Q{i} is a calculation, so list the numbers to check in expected.")
        return problems
    return check


async def edit(state: CaseEditState) -> dict[str, Any]:
    ctx = state["context"]
    history: list[BaseMessage] = []
    for m in state.get("history", [])[-10:]:
        history.append(HumanMessage(m["content"]) if m["role"] == "user" else AIMessage(m["content"]))
    case = dict(state["case"])
    for q in case["questions"]:
        q["expected"] = (q.get("expected") or {}).get("values", []) if isinstance(q.get("expected"), dict) else (q.get("expected") or [])
    user = (
        f"Subject: {ctx['subject']}\nDay {ctx['day']}: {ctx['topic']} ({day_type_label(ctx['day_type'])} day)\n\n"
        f"Current case (JSON):\n{json.dumps(case, ensure_ascii=False)}\n\n"
        f"Admin's request: {state['request']}"
    )
    result = await structured(CaseEditResult, CASE_EDIT_SYSTEM, user, history=history, check=_check(state["case"]))
    return {"result": result.model_dump()}


def build() -> StateGraph:
    g = StateGraph(CaseEditState)
    g.add_node("edit", edit, retry_policy=RetryPolicy(max_attempts=2))
    g.add_edge(START, "edit")
    g.add_edge("edit", END)
    return g


async def run(case: dict[str, Any], context: dict[str, Any], history: list[dict[str, str]], request: str) -> dict[str, Any]:
    graph = build().compile()
    out = await graph.ainvoke({"case": case, "context": context, "history": history, "request": request})
    return out["result"]
