# Demo walkthrough script (target 2:45)

About 420 spoken words, roughly 150 per minute. **SHOW** is what's on screen; the quoted text is what
you say. Use the timings as checkpoints: if you're more than 10 s behind, skip the part marked *(cut)*.

## Before you record

- Start the web app (`.venv\Scripts\python -m scout.web`) and open one finished brief, e.g.
  Engineer, Texas, at http://127.0.0.1:8000.
- In the editor, open these files in tabs, in this order: `README.md` (diagram), `scout/graph.py`,
  `scout/state.py`, `scout/nodes.py`, `scout/tools.py`, `scout/llm.py`.
- Set the editor font to 16–18 pt, hide the sidebar and terminal, and **never show `.env`**.
- Line numbers below match the current code; check them again if you edit a file.

---

## 0:00 – 0:15 · What it is

**SHOW:** the finished Texas brief in the browser (the KPI panel and insights).

> "This is the Talent Market Scout Agent. Give it a role and a location, and it produces a market
> brief: open jobs, pay, skills and how hard the role is to hire. Every number traces back to real
> Adzuna postings."

## 0:15 – 0:45 · The graph

**SHOW:** the diagram in `README.md`, then `scout/graph.py` lines 53–82 (`build_graph`).

> "It's one LangGraph StateGraph with twelve nodes, and every decision is a conditional edge, not
> hidden in a prompt. `route_clarity`: is the request clear, or do we ask? `route_approval`: did the
> user approve the search plan? `route_enough`: enough relevant postings? If not, it broadens the
> search at most twice, then continues and says so in the brief."

**SHOW:** `graph.py` line 50, `[Send("analyse_batch", b) ...]`.

> "Then it fans out with Send: batches of 25 postings analysed in parallel, at most six at a time."

## 0:45 – 1:00 · The state

**SHOW:** `scout/state.py` lines 17–48.

> "The state is a typed dict grouped by stage. Fields that parallel batches or several nodes write
> have reducers: assumptions append, analysis merges, so no write is lost."

## 1:00 – 1:35 · Human in the loop

**SHOW:** `scout/nodes.py` line 92, `interrupt(...)` in `clarify`.

> "There are two pauses, both before any search. For 'Engineer, Texas' the model can't tell software
> from civil, or the state from a city, so `clarify` calls `interrupt` with up to three questions.
> The run is checkpointed under a thread id and resumed with `Command(resume=answers)`. The answers
> go back to `assess_clarity`, so a vague answer gets one more round, capped at two."

**SHOW:** `nodes.py` line 135 (`approve_plan`), then the plan page in the browser for a second.

> "The second pause shows the search plan. An edit is validated and shown again; only an unchanged
> plan starts the search."

## 1:35 – 1:55 · Tool calling

**SHOW:** `scout/tools.py` line 28, then `nodes.py` line 172, `bind_tools`.

> "Adzuna is a LangChain tool bound to the model, and the model chooses the calls, one per title
> variant. The tool returns a short summary as content and the postings as an artifact, so hundreds
> of postings never enter the model's context."

## 1:55 – 2:25 · Key decision: the LLM reads and writes, Python counts

**SHOW:** `nodes.py` lines 374–381 in `write_brief`.

> "The biggest decision: the LLM never produces a number. It judges relevance, extracts skills and
> writes the narrative; every count and median comes from Python. The brief writer must cite fact
> ids. An insight that cites nothing is dropped, and each takes the confidence of its weakest fact:
> High from 30 postings, Medium from ten, otherwise Low."

**SHOW:** `scout/llm.py` line 71, `structured`. *(cut)*

> "Output is Pydantic. A malformed answer is retried, then sent to a stronger model, then a
> rule-based fallback, and the run notes say so."

## 2:25 – 2:45 · Honest limits and close

**SHOW:** the brief's run notes in the browser.

> "Its limits: Adzuna only gives description snippets, so skills are under-counted, and Indian pay
> data is thin, so the Bangalore band rests on five postings and is marked Low. Next, I'd add a
> second jobs source, full descriptions, and a LangGraph Store for preferences like currency. Thanks."

---

## Likely follow-up questions (for the live interview)

- **Why does `clarify` re-run on resume?** LangGraph replays the node from the top, and `interrupt`
  then returns the resume value. Nothing before the `interrupt` call has side effects.
- **Why 30 for High?** It's enough postings that one employer or a few odd ads can't swing the
  result, and it's also the "enough postings" threshold (`stats.py`, line 19).
- **What if the model doesn't call the tool?** `fetch` builds the calls from the plan itself
  (`nodes.py`, lines 174–176).
- **Why no pause before broadening?** It's bounded at two retries and reported in the brief; asking
  again would stall the run for little gain.
