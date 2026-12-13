# Talent Market Scout Agent: write-up

A LangGraph agent that turns a hiring request ("Engineer, Texas") into a market brief: open jobs, pay,
skills and a hiring outlook. Every number in the brief traces back to real Adzuna postings.

## Architecture

```
intake → assess_clarity ─clear?─► plan_search → approve_plan ─approved?─► fetch → tools → collect ─enough?─► Send × N analyse_batch → compute → write_brief
              ▲    │ no                          [interrupt] ◄┘ edited        ▲                     │ too few (≤ 2)
              └─ clarify [interrupt]                                         └────── broaden ◄─────┘
```

**Graph.** 12 nodes. The three decisions are conditional edges, so routing lives in the graph, not
in a prompt: `route_clarity` (ask or skip), `route_approval` (fetch only an approved plan) and
`route_enough` (broaden, or fan out batches of 25 postings with `Send`, at most 6 in flight).

**State.** `ScoutState` is a typed dict grouped by stage: input, clarification, search, analysis and
run notes. Fields written by several nodes or parallel batches have reducers (`assumptions` and
`clarifications` append, `analysis` merges per-batch results, `messages` uses `add_messages`), so
no write is lost.

**Why this shape:**

- **The LLM reads and writes; Python counts.** The model plans, judges relevance, extracts skills and
  writes the narrative. Every number comes from `stats.py`. The brief writer sees numbered facts and
  must cite fact ids; Python attaches counts, confidence and evidence, and drops uncited insights.
- **Adzuna is a `@tool` bound to the model.** The model picks the calls (title variants, date range).
  The tool returns a short summary as content and the postings as an artifact, so hundreds of
  postings never enter the context.
- **Confidence from evidence.** High ≥ 30 postings, Medium 10–29, Low < 10; an insight takes the
  confidence of its weakest fact. Disclosed pay and Adzuna estimates are kept apart; a band needs 5
  postings that publish pay, otherwise it uses labelled estimates capped at Medium.
- **Structured output that can't fail silently.** Every LLM output is a Pydantic model: two tries,
  then `gpt-4.1`, then a rule-based fallback, each recorded in the run notes.
- **Zero setup.** Adzuna pages and LLM answers are cached on disk for 24 h. Web runs and checkpoints
  share one SQLite file, so history and paused runs survive restarts.

## Human in the loop

Two pauses, both before any search. Each calls `interrupt()`. The run is checkpointed under a
`thread_id` (`MemorySaver` in the CLI, `SqliteSaver` in the web app) and resumed with
`Command(resume=...)` on that thread, from a terminal prompt or a later HTTP request. LangGraph re-runs
the node from the top and `interrupt` returns the reply; nothing before it has side effects.

1. **Clarify.** If the LLM judges the role or location too vague, `clarify` asks 1–3 questions.
   Answers go into state and the graph returns to `assess_clarity`, so a vague answer can trigger one
   more round. After two rounds it takes the likeliest meaning and records it as an assumption.
   "Data Analyst, Bangalore" skips this; "Engineer, Texas" asks which engineer and which part of Texas.
2. **Approve the plan.** `approve_plan` shows the titles, location, dates and target. Unchanged
   fields mean approval. Edited fields are validated against `SearchPlan`, applied, recorded, and
   the plan is shown again; an invalid edit (999 days) is rejected. Later broadening is automatic
   and reported in the brief.

## Failure modes

- **Skills are under-counted.** Adzuna returns about 500 characters of each description, so skill
  shares reflect snippets, and skill insights usually come out Low.
- **Thin pay data in India.** Few postings publish pay and Adzuna has no estimates there: the
  Bangalore band rests on 5 postings, tagged Low.
- **Relevance depends on the prompt.** My first prompt rejected 37 of 81 Bangalore postings; "same
  occupation; when unsure, keep it" fixed that, but borderline titles remain judgement calls.
- **The outlook is demand-side only.** With no candidate-supply data, the outlook is the model's
  judgement from volume, employers, recency and skills.
- **Period inference can misfire.** A low annual salary with no period could be read as monthly;
  every inference is listed as an assumption.
- **Local, exact-match caching; users are browsers.** History follows a cookie, not a person.

## What's next

1. A second source (Jooble) for more postings and Indian pay data.
2. A capped tool that fetches full descriptions when snippets are too thin for skills.
3. Long-term memory: a LangGraph `Store` for preferences such as currency.
4. Redis for cache and sessions, Postgres for postings and runs, and a hosted deployment.
5. Real accounts, so history follows a person.
6. An evaluation set of requests with hand-checked expectations to catch prompt regressions.
