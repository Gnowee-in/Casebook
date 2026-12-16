"""Suggest one general rule from a hand edit or a changed mark (or none)."""

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from casebook.ai.llm import structured
from casebook.ai.prompts import RULE_FROM_EDIT_SYSTEM, RULE_FROM_MARK_SYSTEM
from casebook.ai.schemas import RuleSuggestion


class RuleState(TypedDict, total=False):
    kind: str  # edit | mark
    context: str
    changes: str
    suggestion: dict[str, Any]


async def suggest(state: RuleState) -> dict[str, Any]:
    system = RULE_FROM_MARK_SYSTEM if state["kind"] == "mark" else RULE_FROM_EDIT_SYSTEM
    user = f"{state['context']}\n\nChanges:\n{state['changes']}"
    result = await structured(RuleSuggestion, system, user)
    return {"suggestion": result.model_dump()}


def build() -> StateGraph:
    g = StateGraph(RuleState)
    g.add_node("suggest", suggest, retry_policy=RetryPolicy(max_attempts=2))
    g.add_edge(START, "suggest")
    g.add_edge("suggest", END)
    return g


async def run(kind: str, context: str, changes: str) -> dict[str, Any]:
    out = await build().compile().ainvoke({"kind": kind, "context": context, "changes": changes})
    return out["suggestion"]
