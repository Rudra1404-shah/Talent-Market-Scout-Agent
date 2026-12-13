# Talent Market Scout Agent: write-up

A LangGraph agent that turns a hiring request ("Engineer, Texas") into a market brief: open jobs,
pay, skills and a hiring outlook. It asks the user when the request is unclear, and every number in
the brief traces back to real Adzuna postings.

## Architecture

```
START → intake → assess_clarity ──clear?──► plan_search → approve_plan ──approved?──► fetch → tools → collect ──enough?──► Send × N
                     ▲      │ no                             [interrupt] ◄┘ edited       ▲                     │ too few        │
                     │      ▼                                                            └──── broaden ◄───────┘ (≤ 2)          ▼
                     └── clarify  [interrupt]                                    END ◄── write_brief ◄── compute ◄── analyse_batch
```

**Graph.** There are 12 nodes. Every decision is a conditional edge, so the routing is visible in
the graph, not hidden inside a prompt:

- `route_clarity` sends the run to `clarify` or skips it.
- `route_approval` starts fetching only when the user approved the plan unchanged; an edited plan
  goes back to `approve_plan`.
- `route_enough` sends it to `broaden`, or fans out to `analyse_batch` (one task per batch of 25
  postings) with the `Send` API.

**State.** `ScoutState` is a typed dict grouped by stage: input, clarification, search, analysis
and run notes. Fields that several nodes or parallel tasks write to have reducers, so no write is
lost. `clarifications`, `assumptions` and `warnings` append; `analysis` merges the per-batch
results; `messages` uses `add_messages` for the tool-calling exchange.

## Key decisions

| Decision | Why | Trade-off |
|---|---|---|
| **The LLM reads and writes; Python counts.** The model judges relevance, extracts skills, plans searches and writes the narrative. Every number comes from `stats.py`. | LLMs round and invent numbers. The brief writer only sees numbered facts and must cite fact ids. Python then attaches the count, confidence and evidence links, and drops any insight that cites nothing. | The narrative is limited to the facts I compute. |
| **The jobs API is a `@tool` bound to the model.** The model chooses the calls: one per title variant, title-only or full text, date range. | This meets the tool-calling requirement, and the model adapts the queries to the role. The tool returns a short summary as its content and the full postings as an artifact, so hundreds of postings never enter the model's context. | If the model answers without calling the tool, the node builds the calls from the plan itself. |
| **A cheap filter, then LLM judgement.** Postings are deduplicated by title, company and location, pre-filtered by title words, then the LLM confirms relevance. | Keyword search returns near misses. Code removes the obvious ones for free; the LLM handles the borderline ones (in the Austin run it rejected "AV Control System Programmer" and "Senior Statistical Programmer"). | Rejected titles are listed in the run notes so a reader can check them. |
| **Parallel batches.** `Send` fans out batches of 25 postings, capped at 6 in flight (`max_concurrency`). | Keeps each call well inside the context window, and handles more than 200 postings without slowing to one batch at a time. The cap prevents bursts of about 40 simultaneous calls that would hit API rate limits. | A failed batch is kept with no skills and reported, rather than stopping the run. |
| **Evidence-based confidence.** High is 30 or more postings, Medium 10–29, Low under 10. An insight takes the confidence of the weakest fact it cites. | Simple to explain to a client, and tied to the posting count shown next to it. 30 is also the "enough postings" threshold. | Volume is not quality: 30 snippets can still under-count skills. |
| **Salary rules.** Disclosed pay and Adzuna's *estimated* pay are kept apart. A missing period is inferred (hourly × 2080, monthly × 12) and noted. The band uses disclosed pay if at least 5 postings publish it; otherwise it uses estimates, labelled and capped at Medium. | A pay band should never be presented as stronger than its evidence. | Sometimes no band is recommended at all. |
| **Structured output that can't fail silently.** Every LLM output is a Pydantic model. Each call is tried twice (`gpt-4.1-mini`, or `gpt-4.1` for the brief), then once more on `gpt-4.1`, then a rule-based fallback. | One malformed response shouldn't stop a live run. | Each fallback is recorded in the run notes. |
| **Zero-setup caching and storage.** Adzuna pages and LLM answers are cached on disk for 24 h; web runs and LangGraph checkpoints (`SqliteSaver`) live in one SQLite file; each browser gets an anonymous id cookie, and *My briefs* lists its runs. | A repeated request makes no API calls (20 s → 2 s, no OpenAI cost), which protects the Adzuna quota and survives API outages. History and paused runs outlive restarts. A reviewer can clone and run with no Redis or database to install. | Single machine only. Cache hits need an identical prompt. History is per browser, not per person. |
| **Adzuna only, no scraping.** | Real, licensed data with an official free key, as the assessment requires. | Short description snippets and thin Indian pay data (see below). |

## Human in the loop

There are two pauses, both before anything is searched.

**1. Clarify.** `assess_clarity` uses the LLM to decide whether the role and location are specific
enough to search. If they aren't, `clarify` calls `interrupt({"questions": [...]})` with 1–3 targeted
questions. The run is checkpointed under a `thread_id`: by `MemorySaver` in the CLI, and by
`SqliteSaver` in the web app, so a paused run even survives a server restart.

The run is resumed with `Command(resume=answers)` on the same `thread_id`: from a terminal prompt in
the CLI, or from a later HTTP request in the web app, where the questions page posts the answers.
LangGraph re-runs `clarify` from the top, and `interrupt` now returns the answers. Nothing before
`interrupt` has side effects, so the re-run is safe.

The answers are appended to state and the graph returns to `assess_clarity`, so a vague answer
("idk") can trigger one more round. After two rounds the agent stops asking, takes the most likely
meaning, and records that as an assumption in the brief. A clear request skips the pause:
"Data Analyst, Bangalore" goes straight through, while "Engineer, Texas" asks which engineer and
which part of Texas.

**2. Approve the plan.** `approve_plan` calls `interrupt()` with the search plan: title variants,
location, country, date range, target and title-only. The user resumes it with those fields. If they
are unchanged, that is the approval and the graph moves to `fetch`. If any field changed, the edit is
validated against the `SearchPlan` schema (a form is a trust boundary, like LLM output), applied,
recorded in the run notes, and the plan is shown again. So the search, and every API and LLM call
after it, starts only from a plan the user approved as it stands. An invalid edit, such as 999 days,
is rejected with a message and the plan stays as it was. Later broadening is automatic and is
reported in the brief rather than asked about again.

## Failure modes (what it gets wrong)

- **Skills are under-counted.** Adzuna returns only about 500 characters of each description, so
  "SQL in 7% of Data Analyst postings" reflects the snippets, not the jobs. This is why skill insights
  usually come out Low.
- **Pay evidence is thin in India.** Few Indian postings publish pay, and Adzuna gives no estimates
  there, so the Bangalore band rests on 6 postings, tagged Low.
- **Relevance depends on the prompt.** My first relevance prompt rejected 37 of 81 Bangalore
  postings. With "same occupation; when unsure, mark relevant" it rejects only a few. Borderline
  titles such as Data Engineer vs Data Analyst remain a judgement call.
- **The outlook is demand-side only.** There is no candidate-supply data, so "Competitive" vs "Hard
  to fill" is the model's judgement from volume, employer count, recency and skills.
- **Single source.** Gaps in Adzuna's coverage (small towns, some occupations) show up as thin
  evidence. The agent broadens the search and says so, but it can't fill the gaps.
- **Period inference can misfire.** An unusually low annual salary with no stated period could be
  read as monthly. Every inference is listed as an assumption.
- **Caching is exact-match and local.** A slightly different request misses the cache, and the cache
  and database are files on one machine.
- **Users are browsers.** Without accounts, history follows a cookie, not a person.

## What's next

1. **A second source** (Jooble) for more postings and Indian pay data, deduplicated across sources.
2. **Full descriptions for skills:** a second, capped tool the model calls when the snippets are too thin.
3. **Long-term memory:** a LangGraph `Store` that remembers preferences such as currency across runs.
4. **Shared infrastructure for scale:** Redis for the cache and sessions (shared by several servers,
   with expiry built in) and Postgres for postings and runs (a postings table keyed by query and day,
   so similar requests reuse stored postings), plus a hosted deployment.
5. **Real accounts:** sign-in (for example magic-link email) so history follows a person; the `owner`
   column already holds the id.
6. **Evaluation:** a fixed set of requests with hand-checked expectations (pause or not, relevance
   precision) to catch prompt regressions.
