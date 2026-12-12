"""Runs the graph in the background for the web app and tracks each run's status.

One compiled graph and one checkpointer are shared by all runs; each run is a LangGraph
thread (thread_id = run id). That is what lets a paused run resume later, from a
different HTTP request, at exactly the point where it stopped.
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from langgraph.types import Command

from ..graph import build_graph

log = logging.getLogger(__name__)

Status = Literal["running", "paused", "done", "error"]

STEP_LABELS: dict[str, str] = {
    "intake": "Read the request",
    "assess_clarity": "Checked the request is clear",
    "clarify": "Received your answers",
    "plan_search": "Planned the search",
    "fetch": "Chose the job searches to run",
    "tools": "Fetched postings from Adzuna",
    "collect": "Removed duplicates and off-target postings",
    "broaden": "Too few postings: broadened the search",
    "analyse_batch": "Analysed a batch of postings for relevance and skills",
    "compute": "Computed pay, demand and skill statistics",
    "write_brief": "Wrote the market brief",
}


@dataclass
class Run:
    id: str
    request: dict[str, Any]
    status: Status = "running"
    steps: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    error: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def config(self) -> dict[str, Any]:
        return {"configurable": {"thread_id": self.id}}

    @property
    def step_labels(self) -> list[str]:
        return [STEP_LABELS.get(s, s) for s in self.steps]


class RunManager:
    def __init__(self, graph=None):
        self.graph = graph or build_graph()
        self.runs: dict[str, Run] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ lifecycle

    def create(self, raw_request: dict[str, Any]) -> Run:
        run = Run(id=uuid.uuid4().hex[:12], request=raw_request)
        with self._lock:
            self.runs[run.id] = run
        return run

    def get(self, run_id: str) -> Run | None:
        return self.runs.get(run_id)

    def recent(self, limit: int = 8) -> list[Run]:
        return sorted(self.runs.values(), key=lambda r: r.created_at, reverse=True)[:limit]

    def start(self, run_id: str) -> None:
        run = self.runs[run_id]
        self._drive(run, {"raw_request": run.request})

    def submit_answers(self, run_id: str, answers: dict[str, str]) -> bool:
        """Mark a paused run as running again. Returns False if it was not paused."""
        with self._lock:
            run = self.runs.get(run_id)
            if not run or run.status != "paused":
                return False
            run.status, run.questions = "running", []
        return True

    def resume(self, run_id: str, answers: dict[str, str]) -> None:
        self._drive(self.runs[run_id], Command(resume=answers))

    # ------------------------------------------------------------------ results

    def result(self, run_id: str) -> dict[str, Any]:
        """Final state for a finished run: the brief plus the postings its evidence points to."""
        values = self.graph.get_state(self.runs[run_id].config).values
        postings = values.get("postings", {})
        evidence = {pid: {"title": p.get("title"), "company": p.get("company"),
                          "location": p.get("location"), "url": p.get("url")}
                    for pid, p in postings.items()}
        return {"brief": values.get("brief"), "markdown": values.get("brief_markdown", ""),
                "evidence": evidence, "stats": values.get("stats", {})}

    # ------------------------------------------------------------------ internals

    def _drive(self, run: Run, payload: Any) -> None:
        """Run the graph until it finishes or pauses, recording each node as it completes."""
        try:
            for update in self.graph.stream(payload, run.config, stream_mode="updates"):
                run.steps.extend(node for node in update if not node.startswith("__"))
            snapshot = self.graph.get_state(run.config)
            if snapshot.interrupts:
                run.questions = list(snapshot.interrupts[0].value.get("questions", []))
                run.status = "paused"
            elif snapshot.values.get("brief"):
                run.status = "done"
            else:
                run.status, run.error = "error", "The run ended without producing a brief."
        except Exception as exc:  # never let a background run die silently
            log.exception("Run %s failed", run.id)
            run.status, run.error = "error", f"{type(exc).__name__}: {exc}"
