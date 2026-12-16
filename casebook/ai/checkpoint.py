"""LangGraph runner with a SQLite checkpointer, so long jobs resume after a restart."""

from typing import Any

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import StateGraph

from casebook.config import settings


async def run_graph(
    builder: StateGraph, initial: dict[str, Any], thread_id: str, *, max_concurrency: int | None = None
) -> dict[str, Any]:
    """Run a graph to the end. If this thread already has an unfinished
    checkpoint (the server stopped mid-run), continue from it instead."""
    async with AsyncSqliteSaver.from_conn_string(str(settings.checkpoint_path)) as saver:
        graph = builder.compile(checkpointer=saver)
        config: dict[str, Any] = {"configurable": {"thread_id": thread_id}, "recursion_limit": 1000}
        if max_concurrency:
            config["max_concurrency"] = max_concurrency
        snapshot = await graph.aget_state(config)
        if snapshot and snapshot.next:
            return await graph.ainvoke(None, config)
        return await graph.ainvoke(initial, config)
