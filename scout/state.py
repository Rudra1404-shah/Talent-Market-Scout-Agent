"""The graph's typed state. Every node reads from and writes to this."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


def merge_dicts(left: dict | None, right: dict | None) -> dict:
    """Reducer: combine the per-batch analysis results written by parallel Send tasks."""
    return {**(left or {}), **(right or {})}


class ScoutState(TypedDict, total=False):
    # --- input -----------------------------------------------------------------
    raw_request: dict[str, Any]          # what the user typed: role, location, optional details

    # --- clarification (human in the loop) ----------------------------------------
    request: dict[str, Any]              # normalised HiringRequest (updated after each answer)
    is_clear: bool                       # output of the "Request clear?" decision
    pending_questions: list[str]         # questions shown at the pause
    clarifications: Annotated[list[dict[str, str]], operator.add]   # [{question, answer}], appended
    clarify_rounds: int                  # how many times we paused (capped)

    # --- search ------------------------------------------------------------------
    search_plan: dict[str, Any]          # SearchPlan: titles, location, date range, target
    plan_approved: bool                  # output of the "Plan approved?" decision (user kept it unchanged)
    plan_note: str                       # message shown at the next approval pause (edit applied / rejected)
    messages: Annotated[list[AnyMessage], add_messages]   # tool-calling conversation for the fetch step
    postings: dict[str, dict[str, Any]]  # deduplicated postings keyed by id
    postings_fetched: int                # raw count before dedupe, across all attempts
    relevant_count: int                  # postings passing the relevance filter
    search_totals: dict[str, int]        # Adzuna's own match count per searched title (latest attempt)
    broaden_retries: int                 # 0..2

    # --- analysis and output -----------------------------------------------------
    # per-posting {relevant, skills} from the LLM; parallel batches each add their slice
    analysis: Annotated[dict[str, dict[str, Any]], merge_dicts]
    stats: dict[str, Any]                # numbers computed in Python
    brief: dict[str, Any]                # final MarketBrief (JSON-ready)
    brief_markdown: str

    # --- run notes (appended by any node) ----------------------------------------
    assumptions: Annotated[list[str], operator.add]
    warnings: Annotated[list[str], operator.add]
