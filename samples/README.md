# Sample runs

Both runs used real Adzuna postings and OpenAI models (generated 2026-12-13).
Each folder holds the final brief as JSON and Markdown, plus `questions.json` with the
request and every pause: the clarifying questions with their answers, and the search plan
the user approved before any posting was fetched.

| Folder | Request | What it shows |
|---|---|---|
| [1-clear-data-analyst-bangalore](1-clear-data-analyst-bangalore/brief.md) | Data Analyst, Bangalore | Clear request: no clarifying questions. One pause to approve the search plan (3 title variants, Bangalore, last 30 days), then straight to the brief. 85 postings fetched, 71 judged relevant. Only 5 disclose pay, so the salary band is marked Low confidence. Adzuna gives no salary estimates for India. |
| [2-ambiguous-engineer-texas](2-ambiguous-engineer-texas/brief.md) | Engineer, Texas | Ambiguous request: the graph pauses with 2 questions (which engineer? whole state or a city?) and resumes with "Software engineer" / "Austin". It then pauses again to approve the search plan, and the brief covers 207 relevant postings. Shows disclosed pay (43 postings, High confidence) kept apart from labelled Adzuna estimates (163 postings, capped at Medium). |

Reproduce (press Enter at the plan prompt to approve it, or `e` to edit it):

```powershell
.venv\Scripts\python -m scout "Data Analyst" "Bangalore"
.venv\Scripts\python -m scout "Engineer" "Texas" --answer "Software engineer" --answer "Austin"
```

Live data changes daily, so counts will differ on a re-run.
