# Talent Market Scout Agent

A human-in-the-loop LangGraph agent that turns a hiring request ("Data Analyst, Bangalore") into an
evidence-backed market brief: how many postings are open, what they pay, which skills employers want,
and how hard the role will be to fill. It asks clarifying questions when the request is ambiguous.

> Work in progress: full README (architecture, limitations, samples) is coming on Day 2.

## Setup

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env   # then fill in OPENAI_API_KEY, ADZUNA_APP_ID, ADZUNA_APP_KEY
```

## Run the web app (FastAPI + Jinja2 templates)

```powershell
.venv\Scripts\python -m scout.web
```

Open http://127.0.0.1:8000, enter a role and a location, and follow the run. If the request is
ambiguous the graph pauses (`interrupt()`) and the page shows the questions; submitting the answers
resumes the same LangGraph thread with `Command(resume=...)`. The finished brief links every insight
to the postings behind it and can be downloaded as JSON or Markdown.

| Route | Purpose |
|---|---|
| `GET /` | Request form and recent runs |
| `POST /runs` | Start a run in the background, redirect to its page |
| `GET /runs/{id}` | Progress, clarifying questions, the brief, or the error |
| `POST /runs/{id}/answers` | Answer the questions and resume the paused graph |
| `GET /runs/{id}/brief.json`, `/brief.md` | Download the brief |
| `GET /api/runs/{id}` | Run status as JSON (polled by the progress page) |

Runs are kept in memory (`MemorySaver`), so they are lost when the server restarts.

## Run from the command line

```powershell
.venv\Scripts\python -m scout "Data Analyst" "Bangalore"
.venv\Scripts\python -m scout "Engineer" "Texas"
```

The second one pauses and asks questions in the terminal. Each run writes `brief.json`, `brief.md` and
`questions.json` to `runs/<role>-<location>-<time>/`.

## Tests (offline, no keys needed)

```powershell
.venv\Scripts\python -m pytest -q
```
