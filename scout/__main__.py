"""Command-line runner.

    python -m scout "Data Analyst" "Bangalore"
    python -m scout "Engineer" "Texas"                      # pauses and asks
    python -m scout "Engineer" "Texas" --answer "Software engineer, Austin"   # non-interactive
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path

from langgraph.types import Command

from .config import quiet_http_logs
from .graph import build_graph


def run(role: str, location: str, *, seniority: str | None = None, work_mode: str | None = None,
        currency: str | None = None, answers: list[str] | None = None, out_dir: Path = Path("runs"),
        interactive: bool = True) -> Path:
    graph = build_graph()
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}
    raw = {"role": role, "location": location, "seniority": seniority, "work_mode": work_mode, "currency": currency}
    queued = list(answers or [])
    asked: list[dict] = []

    result = graph.invoke({"raw_request": raw}, config)
    while "__interrupt__" in result:                      # the graph paused at `clarify`
        questions = result["__interrupt__"][0].value["questions"]
        reply: dict[str, str] = {}
        print("\nThe agent needs a little more detail:")
        for q in questions:
            if queued:
                a = queued.pop(0)
                print(f"  ? {q}\n  > {a}")
            elif interactive:
                a = input(f"  ? {q}\n  > ")
            else:
                a = ""
                print(f"  ? {q}\n  > (no answer)")
            reply[q] = a
        asked.append({"questions": questions, "answers": reply})
        result = graph.invoke(Command(resume=reply), config)   # resume on the same thread

    out = out_dir / f"{_slug(role)}-{_slug(location)}-{datetime.now():%Y%m%d-%H%M%S}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "brief.json").write_text(json.dumps(result["brief"], indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "brief.md").write_text(result["brief_markdown"], encoding="utf-8")
    (out / "questions.json").write_text(json.dumps({"request": raw, "rounds": asked}, indent=2), encoding="utf-8")
    print("\n" + result["brief_markdown"])
    print(f"Saved to {out}")
    return out


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "x"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="scout", description="Talent Market Scout Agent")
    p.add_argument("role")
    p.add_argument("location")
    p.add_argument("--seniority")
    p.add_argument("--work-mode", choices=["remote", "hybrid", "on-site"])
    p.add_argument("--currency")
    p.add_argument("--answer", action="append", help="Pre-supplied answer to a clarifying question (repeatable)")
    p.add_argument("--non-interactive", action="store_true", help="Never prompt; unanswered questions stay blank")
    p.add_argument("--out", default="runs", help="Output folder")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    quiet_http_logs()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    run(args.role, args.location, seniority=args.seniority, work_mode=args.work_mode, currency=args.currency,
        answers=args.answer, out_dir=Path(args.out), interactive=not args.non_interactive)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
