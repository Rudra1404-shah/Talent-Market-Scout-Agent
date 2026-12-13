"""Graph nodes. Each takes the current ScoutState and returns only the fields it changes."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.types import interrupt

from . import prompts
from .config import ADZUNA_COUNTRIES, settings
from .llm import StructuredOutputError, get_llm, structured
from .render import to_markdown
from .schemas import (BatchAnalysis, BriefDraft, ClarificationQA, ClarityAssessment, HiringOutlook,
                      HiringRequest, Insight, MarketBrief, Posting, Recommendations, RunNotes,
                      SalaryBand, SearchPlan)
from .state import ScoutState
from .stats import CONFIDENCE_RANK, MEDIUM_MIN, build_facts, canonical_skill, compute_stats, confidence_for
from .tools import TOOLS

log = logging.getLogger(__name__)

MIN_POSTINGS_FOR_BAND = 5
_FACT_REF = re.compile(r"\s*\((?:fact[_ ]?ids?:?\s*)?F\d+(?:\s*,\s*F\d+)*\)", re.IGNORECASE)


# =============================================================================== intake

def intake(state: ScoutState) -> dict[str, Any]:
    """Step 1: store the raw request and initialise counters."""
    raw = {k: v for k, v in (state.get("raw_request") or {}).items() if v not in (None, "")}
    return {
        "raw_request": raw,
        "clarify_rounds": 0,
        "broaden_retries": 0,
        "postings": {},
        "postings_fetched": 0,
        "relevant_count": 0,
    }


# =============================================================================== clarify

def assess_clarity(state: ScoutState) -> dict[str, Any]:
    """Decision 1 (LLM): is the request clear enough to search? Re-run after every answer."""
    rounds = state.get("clarify_rounds", 0)
    final_round = rounds >= settings.max_clarify_rounds
    system = prompts.CLARITY.format(
        final_round=prompts.CLARITY_FINAL_ROUND.format(rounds=rounds) if final_round else "")
    context = {"request": state.get("raw_request", {}), "clarifications_so_far": state.get("clarifications", [])}
    try:
        result = structured(ClarityAssessment, [SystemMessage(system), HumanMessage(json.dumps(context))])
    except StructuredOutputError as exc:
        # Cannot interpret the request with the LLM: proceed on the raw text rather than crash.
        raw = state.get("raw_request", {})
        req = HiringRequest(role=raw.get("role", "unknown"), location=raw.get("location", ""),
                            country_code=raw.get("country_code", "us"))
        return {"request": req.model_dump(), "is_clear": True, "pending_questions": [],
                "warnings": [f"Could not assess the request with the LLM ({exc}); used it as typed."]}

    is_clear = result.is_clear or final_round or not result.questions
    update: dict[str, Any] = {
        "request": result.request.model_dump(),
        "is_clear": is_clear,
        "pending_questions": [] if is_clear else result.questions[:3],
    }
    if is_clear:
        assumptions = list(result.assumptions)
        if final_round and not result.is_clear:
            assumptions.append(f"Request still ambiguous after {rounds} round(s) of questions; "
                               "proceeded with the most likely interpretation.")
        update["assumptions"] = assumptions
        if result.request.country_code.lower() not in ADZUNA_COUNTRIES:
            update["warnings"] = [f"Country '{result.request.country_code}' is not covered by Adzuna; "
                                  "the search will return no postings."]
    return update


def clarify(state: ScoutState) -> dict[str, Any]:
    """Human in the loop: pause the graph and wait for answers.

    On resume LangGraph re-runs this node from the top and `interrupt` returns the value
    passed in Command(resume=...). Nothing before `interrupt` has side effects, so the
    re-run is safe.
    """
    questions = state.get("pending_questions", [])
    answer = interrupt({"questions": questions, "request": state.get("request")})
    qa = _pair_answers(questions, answer)
    return {"clarifications": qa, "clarify_rounds": state.get("clarify_rounds", 0) + 1, "pending_questions": []}


def _pair_answers(questions: list[str], answer: Any) -> list[dict[str, str]]:
    if isinstance(answer, dict):
        return [{"question": q, "answer": str(answer.get(q, "")).strip() or "(no answer)"} for q in questions]
    if isinstance(answer, list):
        padded = list(answer) + [""] * len(questions)
        return [{"question": q, "answer": str(a).strip() or "(no answer)"} for q, a in zip(questions, padded)]
    # A single free-text answer covers all the questions.
    return [{"question": " / ".join(questions), "answer": str(answer).strip() or "(no answer)"}]


# =============================================================================== search

def plan_search(state: ScoutState) -> dict[str, Any]:
    """Step 3a (LLM): titles, location, date range and target number of postings."""
    req = state["request"]
    system = prompts.PLAN.format(target=settings.target_postings)
    try:
        plan = structured(SearchPlan, [SystemMessage(system), HumanMessage(json.dumps(req))])
    except StructuredOutputError as exc:
        plan = SearchPlan(title_variants=[req["role"]], location=req["location"], country_code=req["country_code"],
                          max_days_old=30, target_postings=settings.target_postings,
                          rationale="Fallback plan: the LLM could not produce one.")
        return {"search_plan": plan.model_dump(), "warnings": [f"Search plan fell back to defaults ({exc})."]}
    return {"search_plan": plan.model_dump()}


PLAN_FIELDS = ("title_variants", "location", "country_code", "max_days_old", "target_postings", "title_only")


def approve_plan(state: ScoutState) -> dict[str, Any]:
    """Human in the loop #2: pause before any fetching so the user can check the search plan.

    The resume value is the plan's editable fields as the user left them. Unchanged = approved,
    and the graph moves on to `fetch`. Changed = the edits are validated, applied, and the plan is
    shown again, so the search only starts from a plan the user approved without changes.
    Nothing before `interrupt` has side effects, so the re-run on resume is safe.
    """
    plan = state["search_plan"]
    reply = interrupt({"kind": "approve_plan", "plan": {k: plan[k] for k in PLAN_FIELDS},
                       "rationale": plan.get("rationale", ""), "request": state.get("request"),
                       "note": state.get("plan_note", "")})
    reply = reply if isinstance(reply, dict) else {}
    edited = {k: _coerce_plan_field(k, reply[k]) for k in PLAN_FIELDS if k in reply}
    changes = {k: v for k, v in edited.items() if v != plan[k]}
    if not changes:
        return {"plan_approved": True, "plan_note": ""}
    try:   # the reply comes from a form: validate it like any LLM output before trusting it
        new = SearchPlan.model_validate({**plan, **changes}).model_dump()
    except ValueError as exc:
        reason = exc.errors()[0]["msg"] if hasattr(exc, "errors") else str(exc)
        return {"plan_approved": False, "plan_note": f"That edit was not applied ({reason}). Please check the values."}
    summary = "; ".join(f"{k} {plan[k]!r} → {new[k]!r}" for k in changes)
    return {"search_plan": new, "plan_approved": False,
            "plan_note": "Your changes were applied. Approve the plan to start the search, or edit it again.",
            "assumptions": [f"Search plan edited by the user: {summary}."]}


def _coerce_plan_field(key: str, value: Any) -> Any:
    """Form values arrive as text: turn them into the plan's types so 'unchanged' compares equal."""
    if key == "title_variants":
        items = value if isinstance(value, list) else re.split(r"[,\n]", str(value))
        return [t.strip() for t in items if str(t).strip()]
    if key == "title_only":
        return value if isinstance(value, bool) else str(value).lower() in ("1", "true", "on", "yes")
    if key in ("max_days_old", "target_postings"):
        try:
            return int(str(value).strip())
        except ValueError:
            return value          # left as text, so validation rejects it with a clear message
    return str(value).strip().lower() if key == "country_code" else str(value).strip()


def fetch(state: ScoutState) -> dict[str, Any]:
    """Step 3b (LLM + tools): the model decides how to call `search_jobs` for the plan."""
    plan = state["search_plan"]
    llm = get_llm().bind_tools(TOOLS)
    msg = llm.invoke([SystemMessage(prompts.FETCH), HumanMessage(f"Search plan:\n{json.dumps(plan, indent=2)}")])
    if not getattr(msg, "tool_calls", None):
        # The model answered in text instead of calling the tool: call it ourselves.
        msg = AIMessage(content="", tool_calls=_default_tool_calls(plan))
    return {"messages": [msg]}


def _default_tool_calls(plan: dict[str, Any]) -> list[dict[str, Any]]:
    titles = plan["title_variants"]
    per_call = plan["target_postings"]     # full target per title; dedupe handles the overlap
    return [{"name": "search_jobs", "id": f"fallback_{i}", "type": "tool_call",
             "args": {"title": t, "location": plan["location"], "country_code": plan["country_code"],
                      "max_days_old": plan["max_days_old"], "limit": per_call,
                      "title_only": plan.get("title_only", True)}}
            for i, t in enumerate(titles)]


_STOP = {"senior", "junior", "lead", "principal", "staff", "entry", "level", "mid", "the", "and", "of",
         "for", "with", "i", "ii", "iii", "sr", "jr", "remote", "hybrid"}
_WORD = re.compile(r"[a-z0-9+#]+")


def _core_tokens(title: str) -> set[str]:
    return {w[:6] for w in _WORD.findall(title.lower()) if w not in _STOP and len(w) > 1}


def title_matches(posting_title: str, title_variants: list[str]) -> bool:
    """Cheap relevance pre-filter: all core words of some title variant appear in the posting title."""
    have = _core_tokens(posting_title)
    return any(tokens and tokens <= have for tokens in map(_core_tokens, title_variants))


def _dedupe_key(p: Posting) -> str:
    """Same title, company and location (ignoring case and punctuation) = same job, e.g. reposts."""
    return "|".join(" ".join(_WORD.findall((x or "").lower())) for x in (p.title, p.company, p.location))


def collect(state: ScoutState) -> dict[str, Any]:
    """Step 3c: read the tool results, dedupe, and pre-filter by title."""
    new_results: list[ToolMessage] = []
    for m in reversed(state.get("messages", [])):
        if isinstance(m, ToolMessage):
            new_results.append(m)
        elif isinstance(m, AIMessage):
            break

    plan = state["search_plan"]
    variants = plan["title_variants"] + [state["request"]["role"]]
    postings = dict(state.get("postings", {}))
    seen = {_dedupe_key(Posting.model_validate(p)) for p in postings.values()}
    fetched, dropped_title, dupes = 0, 0, 0
    warnings: list[str] = []
    totals = dict(state.get("search_totals") or {})
    for tm in new_results:
        artifact = tm.artifact or {}
        if artifact.get("query") and not artifact.get("error"):
            totals[artifact["query"]] = int(artifact.get("total") or 0)
        if artifact.get("error"):
            warnings.append(f"Search for '{artifact.get('query')}' failed: {artifact['error']}")
        for raw in artifact.get("postings", []):
            fetched += 1
            p = Posting.model_validate(raw)
            key = _dedupe_key(p)
            if p.id in postings or key in seen:
                dupes += 1
                continue
            if not title_matches(p.title, variants):
                dropped_title += 1
                continue
            seen.add(key)
            postings[p.id] = p.model_dump(mode="json")

    log.info("collect: fetched=%s dupes=%s off-title=%s kept=%s", fetched, dupes, dropped_title, len(postings))
    return {
        "postings": postings,
        "postings_fetched": state.get("postings_fetched", 0) + fetched,
        "relevant_count": len(postings),
        "search_totals": totals,
        "warnings": warnings,
    }


def broaden(state: ScoutState) -> dict[str, Any]:
    """Too few postings: widen the plan (LLM), with a guaranteed minimum widening."""
    attempt = state.get("broaden_retries", 0) + 1
    old = state["search_plan"]
    system = prompts.BROADEN.format(relevant=state.get("relevant_count", 0), minimum=settings.min_postings,
                                    attempt=attempt, max_attempts=settings.max_broaden_retries,
                                    plan=json.dumps(old, indent=2))
    try:
        plan = structured(SearchPlan, [SystemMessage(system), HumanMessage(json.dumps(state["request"]))])
        new = plan.model_dump()
    except StructuredOutputError:
        new = dict(old)
    # Guarantee the search actually gets wider even if the LLM changed nothing useful.
    new["max_days_old"] = max(new["max_days_old"], min(120, old["max_days_old"] * 2))
    if attempt >= 2:
        # Last retry: search descriptions too, across the whole country.
        new["title_only"] = False
        if new["location"]:
            new["location"] = ""
    return {
        "search_plan": new,
        "broaden_retries": attempt,
        "warnings": [f"Only {state.get('relevant_count', 0)} relevant postings; broadened search "
                     f"(attempt {attempt}): titles={new['title_variants']}, location='{new['location']}', "
                     f"last {new['max_days_old']} days, title_only={new['title_only']}."],
    }


# =============================================================================== analysis

def make_batches(state: ScoutState) -> list[dict[str, Any]]:
    """Split postings into batches small enough for one LLM call (the Send payloads)."""
    postings = list(state.get("postings", {}).values())
    size = settings.analysis_batch_size
    return [{"request": state["request"], "batch": postings[i:i + size],
             "label": f"{i + 1}-{min(i + size, len(postings))} of {len(postings)}"}
            for i in range(0, len(postings), size)]


def analyse_batch(payload: dict[str, Any]) -> dict[str, Any]:
    """Step 4 (LLM), one batch: confirm relevance and extract skills per posting.

    Runs once per batch, in parallel, via LangGraph's Send API. Each run returns its
    slice of `analysis`; the state reducer merges the slices (fan-in) before `compute`.
    """
    req = payload["request"]
    batch = [Posting.model_validate(p) for p in payload["batch"]]
    system = prompts.ANALYSE.format(role=req["role"], location=req["location"])
    items = [{"id": p.id, "title": p.title, "company": p.company,
              "description": p.description[:settings.description_chars]} for p in batch]
    warnings: list[str] = []
    try:
        result = structured(BatchAnalysis, [SystemMessage(system), HumanMessage(json.dumps(items))])
        by_id = {a.id: a for a in result.postings}
    except StructuredOutputError as exc:
        by_id = {}
        warnings.append(f"Analysis of postings {payload['label']} failed ({exc}); kept them as relevant with no skills.")
    missing = [p.id for p in batch if p.id not in by_id]
    if by_id and missing:
        warnings.append(f"The model skipped {len(missing)} posting(s) in batch {payload['label']}; "
                        "kept them as relevant with no skills.")
    analysis = {p.id: {"relevant": by_id[p.id].relevant if p.id in by_id else True,
                       "skills": by_id[p.id].skills if p.id in by_id else []} for p in batch}
    return {"analysis": analysis, "warnings": warnings}


def compute(state: ScoutState) -> dict[str, Any]:
    """Step 4b: every number, in Python."""
    postings = [Posting.model_validate(p) for p in state.get("postings", {}).values()]
    currency = ADZUNA_COUNTRIES.get(state["request"]["country_code"].lower())
    stats = compute_stats(postings, state.get("analysis", {}), currency)
    plan = state.get("search_plan") or {}
    stats["market_size"] = {"totals": state.get("search_totals") or {},
                            "max_days_old": plan.get("max_days_old"),
                            "title_only": plan.get("title_only", True)}
    update: dict[str, Any] = {"stats": stats}
    notes = []
    inferred = stats["salary"]["periods_inferred"]
    if inferred:
        notes.append("Salary period was not stated, so it was inferred from the amount "
                     f"({', '.join(f'{k}: {v}' for k, v in inferred.items())}); hourly x 2080, monthly x 12.")
    requested = state["request"].get("currency")
    if requested and currency and requested.upper() != currency:
        notes.append(f"Pay is reported in {currency}, the currency of the postings; "
                     f"no conversion to {requested.upper()} was made.")
    analysis = state.get("analysis", {})
    rejected = [p.title for p in postings if not analysis.get(p.id, {}).get("relevant", True)]
    if rejected:
        sample = "; ".join(t for t, _ in Counter(rejected).most_common(5))
        notes.append(f"{len(rejected)} of {len(postings)} title-matched postings were judged not relevant "
                     f"to the role by the model and excluded (most common: {sample}).")
    if notes:
        update["assumptions"] = notes
    return update


# =============================================================================== brief

def write_brief(state: ScoutState) -> dict[str, Any]:
    """Step 5 (LLM, structured): narrative from numbered facts; numbers attached in Python."""
    req, stats = state["request"], state["stats"]
    location = req["location"] or req["country_code"].upper()
    facts = build_facts(stats, location)
    facts_by_id = {f["id"]: f for f in facts}
    context = {
        "role": req["role"], "location": location, "seniority": req.get("seniority"),
        "facts": [{"id": f["id"], "text": f["text"]} for f in facts],
        "common_titles": stats["top_titles"],
        "broadened_searches": state.get("broaden_retries", 0),
    }
    warnings: list[str] = []
    try:
        draft = structured(BriefDraft, [SystemMessage(prompts.BRIEF), HumanMessage(json.dumps(context))], strong=True)
    except StructuredOutputError as exc:
        warnings.append(f"Brief writer failed ({exc}); produced a facts-only brief.")
        draft = _fallback_draft(req, stats, facts)

    insights = []
    for d in draft.insights:
        cited = [facts_by_id[i] for i in d.fact_ids if i in facts_by_id]
        if not cited:
            continue   # an insight that cites nothing real is dropped
        text = _FACT_REF.sub("", d.text).strip()      # belt and braces: strip any "(fact_ids: F2)"
        weakest = min(cited, key=lambda f: (CONFIDENCE_RANK[f["confidence"]], f["n_postings"]))
        evidence = list(dict.fromkeys(e for f in cited for e in f["evidence_ids"]))[:5]
        insights.append(Insight(text=text, confidence=weakest["confidence"],
                                n_postings=min(f["n_postings"] for f in cited), evidence_ids=evidence))

    known_skills = {s["skill"].lower(): s["skill"] for s in stats["skills"]}
    lead = [known_skills[s.lower()] for s in (canonical_skill(x) or x for x in draft.lead_skills)
            if s.lower() in known_skills][:5] or [s["skill"] for s in stats["skills"][:5]]

    band, band_note = salary_band(stats["salary"])
    if band_note:
        warnings.append(band_note)
    if stats["relevant_postings"] < settings.min_postings:
        warnings.append(f"Brief is based on only {stats['relevant_postings']} relevant postings "
                        f"(target {settings.min_postings}); treat findings as directional.")

    brief = MarketBrief(
        role=req["role"], location=location, generated_at=datetime.now(timezone.utc),
        summary=draft.summary, insights=insights,
        recommendations=Recommendations(job_title=draft.recommended_title, salary_band=band, lead_skills=lead),
        hiring_outlook=HiringOutlook(rating=draft.outlook, reason=draft.outlook_reason),
        run_notes=RunNotes(
            clarifications=[ClarificationQA(**c) for c in state.get("clarifications", [])],
            postings_fetched=state.get("postings_fetched", 0),
            postings_analysed=stats["relevant_postings"],
            broaden_retries=state.get("broaden_retries", 0),
            sources=stats["sources"],
            assumptions=list(dict.fromkeys(state.get("assumptions", []))),
            warnings=list(dict.fromkeys(state.get("warnings", []) + warnings)),
        ),
    )
    return {"brief": brief.model_dump(mode="json"), "brief_markdown": to_markdown(brief)}


def salary_band(sal: dict[str, Any]) -> tuple[SalaryBand | None, str | None]:
    """Recommend a band from disclosed pay when enough postings publish it; otherwise from the
    jobs board's estimates, labelled as such and capped at Medium confidence."""
    currency = sal.get("currency") or "unknown"
    disclosed_n = sal.get("n", 0)
    if disclosed_n >= MIN_POSTINGS_FOR_BAND:
        return SalaryBand(basis="disclosed", currency=currency, low=sal["p25"], median=sal["median"],
                          high=sal["p75"], n_postings=disclosed_n, confidence=confidence_for(disclosed_n),
                          note="Middle 50% of pay published by employers."), None
    est = sal.get("estimated") or {}
    if est.get("n", 0) >= MIN_POSTINGS_FOR_BAND:
        conf = "Medium" if est["n"] >= MEDIUM_MIN else "Low"
        return SalaryBand(basis="estimated", currency=currency, low=est["p25"], median=est["median"],
                          high=est["p75"], n_postings=est["n"], confidence=conf,
                          note=f"ESTIMATED: only {disclosed_n} posting(s) publish pay, so this band uses the "
                               "jobs board's salary estimates (Adzuna model) for postings that do not. "
                               "Validate before quoting to a client."), (
            f"Only {disclosed_n} postings disclose pay; the salary band is based on Adzuna's estimates "
            f"for {est['n']} postings and is marked as estimated.")
    return None, (f"Only {disclosed_n} postings disclose pay and {est.get('n', 0)} have estimates; "
                  "no salary band recommended.")


def _fallback_draft(req: dict[str, Any], stats: dict[str, Any], facts: list[dict[str, Any]]) -> BriefDraft:
    n = stats["relevant_postings"]
    outlook = "Hard to fill" if n < 10 else "Competitive"
    return BriefDraft(
        summary=f"{n} relevant postings were found for {req['role']} in {req['location']}. "
                "This brief lists the computed facts without narrative.",
        insights=[{"text": f["text"], "fact_ids": [f["id"]]} for f in facts[:6]] or
                 [{"text": "No postings found.", "fact_ids": ["F1"]}],
        recommended_title=(stats["top_titles"][0]["title"] if stats["top_titles"] else req["role"]),
        lead_skills=[s["skill"] for s in stats["skills"][:5]] or [req["role"]],
        outlook=outlook,
        outlook_reason=f"Rule-based fallback from {n} relevant postings.",
    )
