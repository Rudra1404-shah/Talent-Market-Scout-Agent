"""The LangGraph StateGraph: nodes, edges and the two routing decisions.

    START -> intake -> assess_clarity --(clear?)--> plan_search -> approve_plan --(approved?)--> fetch -> tools -> collect
                          ^      | no                                  [interrupt] <-+ edited         ^                 |
                          |      v                                          |        |               |   (enough?)     |
                          +--- clarify [interrupt]                          +--------+            broaden <-- too few --+
                                                                                       | yes / retries used
                                                                    Send x N batches   v
                           END <- write_brief <- compute <- analyse_batch (parallel) <-+
"""

from __future__ import annotations

from typing import Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Send

from . import nodes
from .config import settings
from .state import ScoutState
from .tools import TOOLS


def route_clarity(state: ScoutState) -> Literal["clarify", "plan_search"]:
    """Decision 1: ask the user, or go straight to planning."""
    return "plan_search" if state.get("is_clear") else "clarify"


def route_approval(state: ScoutState) -> Literal["fetch", "approve_plan"]:
    """Decision 2: start fetching only once the user approved the plan without changes."""
    return "fetch" if state.get("plan_approved") else "approve_plan"


def route_enough(state: ScoutState) -> str | list[Send]:
    """Decision 3: enough relevant postings? If not, broaden (at most twice), then continue anyway.

    Continuing fans out: one `analyse_batch` task per batch of postings, run in parallel
    with the Send API. With no postings at all there is nothing to analyse, so go to `compute`.
    """
    if (state.get("relevant_count", 0) < settings.min_postings
            and state.get("broaden_retries", 0) < settings.max_broaden_retries):
        return "broaden"
    batches = nodes.make_batches(state)
    if not batches:
        return "compute"
    return [Send("analyse_batch", b) for b in batches]


def build_graph(checkpointer: BaseCheckpointSaver | None = None):
    g = StateGraph(ScoutState)
    g.add_node("intake", nodes.intake)
    g.add_node("assess_clarity", nodes.assess_clarity)
    g.add_node("clarify", nodes.clarify)
    g.add_node("plan_search", nodes.plan_search)
    g.add_node("approve_plan", nodes.approve_plan)
    g.add_node("fetch", nodes.fetch)
    g.add_node("tools", ToolNode(TOOLS))
    g.add_node("collect", nodes.collect)
    g.add_node("broaden", nodes.broaden)
    g.add_node("analyse_batch", nodes.analyse_batch)
    g.add_node("compute", nodes.compute)
    g.add_node("write_brief", nodes.write_brief)

    g.add_edge(START, "intake")
    g.add_edge("intake", "assess_clarity")
    g.add_conditional_edges("assess_clarity", route_clarity, ["clarify", "plan_search"])
    g.add_edge("clarify", "assess_clarity")          # re-assess with the answers added
    g.add_edge("plan_search", "approve_plan")
    g.add_conditional_edges("approve_plan", route_approval, ["fetch", "approve_plan"])   # edited: show again
    g.add_edge("fetch", "tools")
    g.add_edge("tools", "collect")
    g.add_conditional_edges("collect", route_enough, ["broaden", "analyse_batch", "compute"])
    g.add_edge("broaden", "fetch")
    g.add_edge("analyse_batch", "compute")          # fan-in: waits for every batch
    g.add_edge("compute", "write_brief")
    g.add_edge("write_brief", END)

    return g.compile(checkpointer=checkpointer or MemorySaver())
