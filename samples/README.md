# Sample runs

Both runs used real Adzuna postings and OpenAI models (generated 2026-12-12).
Each folder holds the final brief as JSON and Markdown, plus `questions.json` with the
request, the questions the agent asked and the answers given.

| Folder | Request | What it shows |
|---|---|---|
| [1-clear-data-analyst-bangalore](1-clear-data-analyst-bangalore/brief.md) | Data Analyst, Bangalore | Clear request: no pause, straight to the brief. 87 postings fetched, 75 judged relevant. Only 6 disclose pay, so the salary band is marked Low confidence. Adzuna gives no salary estimates for India. |
| [2-ambiguous-engineer-texas](2-ambiguous-engineer-texas/brief.md) | Engineer, Texas | Ambiguous request: the graph pauses with 2 questions (which engineer? whole state or a city?), resumes with "Software engineer" / "Austin", and brief covers 206 relevant postings. Shows disclosed pay (42 postings) and separately labelled Adzuna estimates (163 postings). |

Reproduce:

```powershell
.venv\Scripts\python -m scout "Data Analyst" "Bangalore"
.venv\Scripts\python -m scout "Engineer" "Texas" --answer "Software engineer" --answer "Austin"
```

Live data changes daily, so counts will differ on a re-run.
