"""Runs the graph in the background for the web app and tracks each run's status.

One compiled graph and one checkpointer are shared by all runs; each run is a LangGraph
thread (thread_id = run id). That is what lets a paused run resume later, from a
different HTTP request, at exactly the point where it stopped.

Both live in one SQLite file (settings.db_path): the `runs` table (who asked what, status,
a one-line summary) and LangGraph's checkpoints (the full state, brief included). So a
user's history and their paused runs survive a server restart. Each run belongs to an
anonymous browser id (`owner`) set as a cookie by the app, since there are no logins.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from ..config import settings
from ..graph import build_graph

log = logging.getLogger(__name__)

Status = Literal["running", "paused", "done", "error"]

STEP_LABELS: dict[str, str] = {
    "intake": "Read the request",
    "assess_clarity": "Checked the request is clear",
    "clarify": "Received your answers",
    "plan_search": "Planned the search",
    "approve_plan": "You approved the search plan",
    "fetch": "Chose the job searches to run",
    "tools": "Fetched postings from Adzuna",
    "collect": "Removed duplicates and off-target postings",
    "broaden": "Too few postings: broadened the search",
    "analyse_batch": "Analysed a batch of postings for relevance and skills",
    "compute": "Computed pay, demand and skill statistics",
    "write_brief": "Wrote the market brief",
}
OPTIONAL_STEPS = {"clarify", "broaden"}


@dataclass
class Run:
    id: str
    request: dict[str, Any]
    owner: str = ""
    status: Status = "running"
    steps: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    error: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    outlook: str | None = None           # filled when done, for the history list
    postings: int | None = None

    @property
    def config(self) -> dict[str, Any]:
        return {"configurable": {"thread_id": self.id}, "max_concurrency": settings.max_concurrency}

    @property
    def step_labels(self) -> list[str]:
        return [STEP_LABELS.get(s, s) for s in self.steps]

    @property
    def stages(self) -> list[dict[str, str]]:
        """The graph's path as a checklist: done, active (next to run) or todo.
        `clarify` and `broaden` only appear when the run actually took that branch."""
        done = set(self.steps)
        nodes = [n for n in STEP_LABELS if n in done or n not in OPTIONAL_STEPS]
        out, active_set = [], self.status != "running"
        for n in nodes:
            state = "done" if n in done else ("todo" if active_set else "active")
            active_set = active_set or state == "active"
            out.append({"label": STEP_LABELS[n], "state": state})
        return out


_SCHEMA = """CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, request TEXT NOT NULL, status TEXT NOT NULL,
    steps TEXT NOT NULL, questions TEXT NOT NULL, error TEXT, outlook TEXT, postings INTEGER,
    created_at TEXT NOT NULL)"""
_COLUMNS = "id, owner, request, status, steps, questions, error, outlook, postings, created_at"


class RunManager:
    def __init__(self, graph=None, db_path=None):
        path = db_path or settings.db_path
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute(_SCHEMA)
        # A run still marked running had its thread killed by a restart; say so instead of spinning forever.
        self.db.execute("UPDATE runs SET status = 'error', error = ? WHERE status = 'running'",
                        ("The server restarted while this run was in progress. Please start it again.",))
        self.db.commit()
        self.graph = graph or build_graph(SqliteSaver(sqlite3.connect(str(path), check_same_thread=False)))
        self.runs: dict[str, Run] = {}      # live runs in this process; the DB is the record
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ storage

    def _save(self, run: Run) -> None:
        row = (run.id, run.owner, json.dumps(run.request), run.status, json.dumps(run.steps),
               json.dumps(run.questions), run.error, run.outlook, run.postings, run.created_at.isoformat())
        with self._lock:
            self.db.execute(f"INSERT OR REPLACE INTO runs ({_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?)", row)
            self.db.commit()

    def _from_row(self, row: tuple) -> Run:
        rid, owner, request, status, steps, questions, error, outlook, postings, created = row
        return self.runs.get(rid) or Run(
            id=rid, owner=owner, request=json.loads(request), status=status, steps=json.loads(steps),
            questions=json.loads(questions), error=error, outlook=outlook, postings=postings,
            created_at=datetime.fromisoformat(created))

    # ------------------------------------------------------------------ lifecycle

    def create(self, raw_request: dict[str, Any], owner: str = "") -> Run:
        run = Run(id=uuid.uuid4().hex[:12], request=raw_request, owner=owner)
        with self._lock:
            self.runs[run.id] = run
        self._save(run)
        return run

    def get(self, run_id: str) -> Run | None:
        if run_id in self.runs:
            return self.runs[run_id]
        with self._lock:
            row = self.db.execute(f"SELECT {_COLUMNS} FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            return None
        run = self._from_row(row)
        with self._lock:
            self.runs[run.id] = run
        return run

    def recent(self, owner: str, limit: int = 8) -> list[Run]:
        """This browser's runs, newest first."""
        with self._lock:
            rows = self.db.execute(f"SELECT {_COLUMNS} FROM runs WHERE owner = ? ORDER BY created_at DESC LIMIT ?",
                                   (owner, limit)).fetchall()
        return [self._from_row(r) for r in rows]

    def start(self, run_id: str) -> None:
        run = self.get(run_id)
        self._drive(run, {"raw_request": run.request})

    def submit_answers(self, run_id: str, answers: dict[str, str]) -> bool:
        """Mark a paused run as running again. Returns False if it was not paused."""
        with self._lock:
            run = self.runs.get(run_id)
            if not run or run.status != "paused":
                return False
            run.status, run.questions = "running", []
        self._save(run)
        return True

    def resume(self, run_id: str, answers: dict[str, str]) -> None:
        self._drive(self.get(run_id), Command(resume=answers))

    # ------------------------------------------------------------------ results

    def pending(self, run_id: str) -> dict[str, Any]:
        """What a paused run is waiting for, read from its checkpoint (so it survives restarts):
        {"kind": "approve_plan", "plan": ...} or the clarifying {"questions": [...]}."""
        snapshot = self.graph.get_state(self.get(run_id).config)
        return dict(snapshot.interrupts[0].value) if snapshot.interrupts else {}

    def result(self, run_id: str) -> dict[str, Any]:
        """Final state for a finished run: the brief plus the postings its evidence points to."""
        values = self.graph.get_state(self.get(run_id).config).values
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
                brief = snapshot.values["brief"]
                run.outlook = (brief.get("hiring_outlook") or {}).get("rating")
                run.postings = (brief.get("run_notes") or {}).get("postings_analysed")
            else:
                run.status, run.error = "error", "The run ended without producing a brief."
        except Exception as exc:  # never let a background run die silently
            log.exception("Run %s failed", run.id)
            run.status, run.error = "error", f"{type(exc).__name__}: {exc}"
        self._save(run)
