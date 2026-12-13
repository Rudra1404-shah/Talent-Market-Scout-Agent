# Talent Market Scout Agent

A human-in-the-loop agent, built with **LangGraph** and **LangChain**, that turns a hiring request
("Data Analyst, Bangalore") into an evidence-backed market brief: how many postings are open, what
they pay, which skills employers ask for, and how hard the role will be to fill. When the request is
ambiguous ("Engineer, Texas") it pauses, asks 1–3 questions, and resumes with the answers. Before
any search it pauses again to show its search plan, which the user approves or edits.

- **Graph:** an explicit `StateGraph` with a typed state, three routing decisions, two `interrupt()`
  pauses (clarify, approve the plan), tool calling, and parallel batch analysis with `Send`.
- **Data:** live postings from the [Adzuna API](https://developer.adzuna.com/). No scraping.
- **LLM:** OpenAI via `langchain-openai`. Every model output is a Pydantic model.
- **Traceable numbers:** all statistics are computed in Python from the postings. The LLM only writes
  the narrative, citing numbered facts, and every insight links back to sample postings.
- **UI:** FastAPI with server-rendered Jinja2 templates, plus a CLI.

Sample output: [samples/](samples/README.md) · Design write-up: [WRITEUP.md](WRITEUP.md) · Challenges faced: [CHALLENGES.md](CHALLENGES.md)

## Setup

Requires Python 3.11+ (tested on 3.12).

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
```

Fill in `.env`:

| Variable | Where to get it |
|---|---|
| `OPENAI_API_KEY` | https://platform.openai.com/api-keys |
| `OPENAI_MODEL`, `OPENAI_MODEL_STRONG` | Fast model for most steps; stronger model for the brief and as fallback |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Free at https://developer.adzuna.com/ |

`.env` is git-ignored. Never commit it.

## Run

**Web app** (FastAPI + Jinja2):

```powershell
.venv\Scripts\python -m scout.web
```

Open http://127.0.0.1:8000, enter a role and a location, and follow the run. If the agent pauses,
the page shows its questions; submitting the answers resumes the same graph thread. It then shows the
search plan (titles, location, country, date range, target, title-only): approve it unchanged to start
the search, or edit any field and the updated plan is shown again for approval.

**Command line:**

```powershell
.venv\Scripts\python -m scout "Data Analyst" "Bangalore"
.venv\Scripts\python -m scout "Engineer" "Texas"
.venv\Scripts\python -m scout "Engineer" "Texas" --answer "Software engineer" --answer "Austin" --non-interactive
```

At the plan pause, press Enter to approve or type `e` to edit each field (Enter keeps a value).
`--non-interactive` approves the plan as proposed.

Options: `--seniority`, `--work-mode remote|hybrid|on-site`, `--currency`, `--out DIR`, `-v`.
Each run writes `brief.json`, `brief.md` and `questions.json` to `runs/<role>-<location>-<time>/`.

**Tests** (offline: a scripted fake LLM and a fake jobs client, no keys needed):

```powershell
.venv\Scripts\python -m pytest -q
```

## How it works

```
START → intake → assess_clarity ──(clear?)──► plan_search → approve_plan ──(approved?)──► fetch → tools → collect
                    ▲      │ no                                 ⏸ interrupt() ◄┘ edited       ▲              │ (enough postings?)
                    │      ▼                                                                 │   too few,   │
                    └─ clarify  ⏸ interrupt()                                             broaden ◄─ < 2 retries
                                                                              │ yes / retries used up
                                                          Send × N batches    ▼
                        END ◄─ write_brief ◄─ compute ◄─ analyse_batch (parallel)
```

| Node | Job | LLM? |
|---|---|---|
| `intake` | Store the raw request, initialise counters | — |
| `assess_clarity` | **Decision 1.** Is the role one occupation and the location searchable? Normalises the request (country code, etc.) | ✓ `ClarityAssessment` |
| `clarify` | `interrupt()` with 1–3 questions; resumed with `Command(resume=answers)`, then back to `assess_clarity`. After 2 rounds the agent stops asking and records its assumption | — |
| `plan_search` | Title variants, location, date range, target count | ✓ `SearchPlan` |
| `approve_plan` | **Decision 2.** `interrupt()` shows the plan before any search. Resumed with the plan's fields: unchanged = approved, go to `fetch`; edited = validated against `SearchPlan`, applied, recorded in the run notes, and shown again | — |
| `fetch` | The model, bound to the `search_jobs` `@tool`, decides the tool calls (falls back to calling it directly if the model answers in text) | ✓ tool calling |
| `tools` | LangGraph `ToolNode` runs the calls; postings travel as the tool's artifact | — |
| `collect` | Dedupe (title + company + location), title pre-filter, record Adzuna's match counts | — |
| `broaden` | **Decision 3.** Too few postings: widen titles, place, date range; the last retry searches descriptions across the whole country | ✓ `SearchPlan` |
| `analyse_batch` | One task per 25 postings, in parallel via `Send`: relevance and skills | ✓ `BatchAnalysis` |
| `compute` | Every number, in Python ([stats.py](scout/stats.py)) | — |
| `write_brief` | Narrative from numbered facts; confidence, counts and evidence attached in Python | ✓ `BriefDraft` |

### State

[`ScoutState`](scout/state.py) is a `TypedDict`. Each field is documented in the file. Reducers:
`clarifications`, `assumptions` and `warnings` append (`operator.add`); `messages` uses `add_messages`
for the tool-calling step; `analysis` merges the dicts written by the parallel batches.

### Confidence and outlook

| Tag | Rule | Why |
|---|---|---|
| High | ≥ 30 postings behind the finding | A few unusual ads or one big employer cannot swing it |
| Medium | 10–29 postings, or any figure based on salary **estimates** | Real signal, but a handful of postings could shift it |
| Low | < 10 postings | Directional only |

An insight takes the confidence of the weakest fact it cites. The hiring outlook (Favourable /
Competitive / Hard to fill) is chosen by the model from posting volume, number of distinct employers,
recency and skill specialisation, with a one-line reason.

### Salary handling

- Adzuna marks some salaries as its own estimate (`salary_is_predicted=1`). These are **never counted as
  disclosed pay**. They're kept in separate `salary_estimated_*` fields and summarised separately.
- The recommended band uses disclosed pay when at least 5 postings publish it. Otherwise it falls back to
  estimates, labelled **"Estimated"**, at Medium confidence at most.
- Pay is converted to annual in the postings' currency. If the period isn't stated, it's inferred from
  the amount per currency (hourly × 2080, monthly × 12) and recorded as an assumption. Outliers beyond
  3 × IQR are dropped.

### Failure handling

| Failure | What happens |
|---|---|
| Adzuna timeout / 429 / 5xx | Retried with exponential backoff (1, 2, 4 s); a search that still fails becomes a warning in the brief |
| Malformed LLM output | Pydantic validation error → retry → strong model → rule-based fallback (plan, analysis or a facts-only brief) |
| Model skips the tool call | The node calls `search_jobs` itself from the plan |
| Model skips postings in a batch | They are kept as relevant with no skills and the brief says so |
| Too few postings | Up to 2 broadened retries, then continue and flag the thin evidence |
| Vague answer to a question | One more round of questions at most, then proceed with a stated assumption |
| > 200 postings | Batches of 25 analysed in parallel |
| Unsupported country | Warning; the brief reports that no postings were found |
| Repeated request | Adzuna pages and LLM answers are cached on disk for 24 h: a repeat makes no API calls and takes seconds |
| Server restart | Web runs and their checkpoints are in SQLite (`.cache/scout.db`): history, briefs and paused runs survive; a run cut off mid-way is marked failed |

### Caching, history and users

- **Adzuna cache:** every results page is stored in `.cache/adzuna/`, keyed by the exact query, for 24 hours.
- **LLM cache:** `llm.py` gives the OpenAI model a LangChain cache backed by the same disk cache
  (`.cache/llm/`). The same prompt to the same model within 24 hours returns the stored answer, so
  re-running a request costs nothing and returns the same brief. Set `SCOUT_LLM_CACHE=0` to always
  call the model.
- **Persistent runs:** the web app keeps a `runs` table and LangGraph's `SqliteSaver` checkpoints in
  one SQLite file, so each run's thread id, state and brief outlive the process.
- **Users without logins:** the first visit sets an anonymous, random browser id in an HttpOnly
  cookie, and every run is saved with it. **My briefs** (`/history`) lists that browser's runs. It
  identifies a browser, not a person: another device or cleared cookies starts a new history. Brief
  links stay shareable.

## Project layout

```
scout/
  graph.py         StateGraph, routing functions
  state.py         ScoutState
  nodes.py         node functions
  prompts.py       system prompts
  schemas.py       Pydantic models (postings, LLM outputs, the brief)
  tools.py         search_jobs @tool
  sources/adzuna.py  Adzuna client: paging, retries, disk cache
  stats.py, salary.py  all numbers
  llm.py           structured output with retry and fallback; disk-backed LLM cache
  cache.py         24 h JSON disk cache (Adzuna pages and LLM answers)
  render.py        brief → Markdown
  web/             FastAPI app, run manager (SQLite runs + checkpoints), Jinja2 templates, CSS
tests/             offline tests with a fake LLM and jobs client
samples/           two real runs
```

## Known limitations

- **Short descriptions:** Adzuna returns only the first ~500 characters of each description, so skill
  counts understate what employers ask for (e.g. SQL appears in 7% of Bangalore Data Analyst postings).
  Skill findings are usually Low confidence for this reason.
- **Pay in India:** few Indian postings publish pay (6 of 75 in the sample), and Adzuna provides no
  salary estimates for India, so Indian salary bands rest on few postings.
- **One source:** results reflect Adzuna's coverage only. Deduplication is within Adzuna.
- **Outlook is a judgement:** without candidate-supply data, the outlook is inferred from demand-side
  signals only.
- **No currency conversion:** pay is reported in the postings' currency, and a different requested
  currency is noted but not converted.
- **Single-machine storage:** caches and runs are local files (disk cache, SQLite), fine for one
  server but not shared across several. There's no long-term memory of user preferences.
- **Exact-match caching:** the LLM cache only hits on an identical prompt, so a slightly different
  request still pays for every call.
- **Anonymous users:** history is per browser, not per person, because there are no accounts.
- **Live data:** counts change daily, so re-running a sample gives different numbers.
