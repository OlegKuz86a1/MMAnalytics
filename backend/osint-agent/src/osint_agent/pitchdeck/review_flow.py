"""One private job per run. Only transitions enter the optional graph, never the deal."""

from __future__ import annotations

import os
from typing import TypedDict


class State(TypedDict, total=False):
    ready: bool
    retry: bool


async def run(steps):
    engine = os.getenv("MMA_REVIEW_ENGINE", "classic")
    if engine == "classic":
        await steps.researcher()
        if not (await steps.analyst())["ready"]:
            return
        await steps.critic()
        await steps.writer()
        if (await steps.verifier())["retry"]:
            await steps.revision()
            await steps.recheck()
        await steps.compare()
        return
    if engine != "langgraph":
        raise ValueError("Invalid MMA_REVIEW_ENGINE")

    from langgraph.graph import END, START, StateGraph
    from langsmith import tracing_context

    # Private material remains in the per-run closures and SQLite journal. No second checkpoint DB.
    async def after_analysis(state):
        return "critic" if state["ready"] else END

    async def after_review(state):
        return "revision" if state["retry"] else "compare"

    graph = StateGraph(State)
    for name in (
        "researcher",
        "analyst",
        "critic",
        "writer",
        "verifier",
        "revision",
        "recheck",
        "compare",
    ):
        graph.add_node(name, getattr(steps, name))
    graph.add_edge(START, "researcher")
    graph.add_edge("researcher", "analyst")
    graph.add_conditional_edges("analyst", after_analysis)
    graph.add_edge("critic", "writer")
    graph.add_edge("writer", "verifier")
    graph.add_conditional_edges("verifier", after_review)
    graph.add_edge("revision", "recheck")
    graph.add_edge("recheck", "compare")
    graph.add_edge("compare", END)
    with tracing_context(enabled=False):
        await graph.compile().ainvoke(
            {"ready": False, "retry": False}, config={"recursion_limit": 12}
        )
