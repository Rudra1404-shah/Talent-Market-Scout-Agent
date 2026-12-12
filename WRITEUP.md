# Talent Market Scout Agent: design write-up

## Architecture

The agent is a LangGraph `StateGraph` with 11 nodes and two routing decisions made in the graph, not
inside prompts:

1. **Request clear?** `assess_clarity` → `clarify` (pause) or `plan_search`.
2. **Enough postings?** `collect` → `broaden` (at most twice) or fan out to `analyse_batch` with `Send`.

The state (`ScoutState`) is grouped by stage: input, clarification, search, analysis, and run notes.
Fields written by several nodes or by parallel tasks have reducers, so nothing is overwritten by
accident: notes and Q&A append, and batch results merge.

The central design choice is **the LLM reads and writes; Python counts**. The model judges relevance,
extracts skills, plans searches and writes the narrative. Every number (counts, recency, quartiles,
disclosure share, skill frequencies) comes from `stats.py`. The brief writer receives numbered facts
and must cite fact ids. Python then attaches the posting count, confidence and evidence links from the
cited facts, and drops any insight that cites nothing real. So a number in the brief can't be invented,
and each insight links to the postings behind it.

The jobs API is a LangChain `@tool` bound to the model. The model decides the calls (one per title
variant, in parallel) and the graph executes them with `ToolNode`. The tool returns a short summary
for the model and the full postings as an artifact, which keeps hundreds of postings out of the
model's context.

## Human in the loop

`clarify` calls `interrupt({"questions": [...]})`. The run is checkpointed (`MemorySaver`) under a
`thread_id`. The CLI, or the web app in a later HTTP request, resumes it with
`Command(resume=answers)`. LangGraph then re-runs `clarify` from the top, and `interrupt` returns the
answers. Nothing before `interrupt` has side effects, so the re-run is safe. The answers are appended
to state and the graph goes back to `assess_clarity`, which can ask once more if an answer was vague.
After two rounds it stops asking, picks the most likely meaning and records that as an assumption. A
clear request skips the pause entirely ("Data Analyst, Bangalore" goes straight through; "Engineer,
Texas" asks which engineer and which part of Texas).

## Failure modes (what it gets wrong)

- **Skills are under-counted.** Adzuna only returns ~500-character description snippets, so "SQL in 7%
  of Data Analyst postings" reflects the snippets, not the jobs. That's why skill findings are tagged Low.
- **Pay evidence is thin in India.** Few Indian employers publish pay, and Adzuna doesn't estimate it
  there, so the Bangalore band rests on 6 postings. In the US and UK, Adzuna's estimates fill the gap; I
  keep them separate from disclosed pay and cap them at Medium confidence.
- **Relevance depends on the prompt.** My first relevance prompt rejected 37 of 81 Bangalore postings,
  including genuine "Senior Analyst, Reporting & Analytics" roles. After I rewrote it ("same occupation,
  when unsure mark relevant") it rejects 6. Borderline titles (Data Engineer vs Data Analyst) remain a
  judgement call, so the brief lists the most common rejected titles for the reader to check.
- **The outlook is demand-side only.** No candidate-supply data, so "Competitive" vs "Hard to fill" is
  the model's judgement from volume, employer count, recency and skills.
- **Single source.** Coverage gaps in Adzuna (small towns, some occupations) show up as thin evidence.
  The agent handles this by broadening and flagging it, but it can't fill the gaps.
- **Period inference can misfire.** When the salary period is missing, it's inferred from the amount,
  so an unusually low annual salary could be read as monthly. This is recorded as an assumption.

## What's next

1. **A second source:** Jooble (free key) for more postings and Indian pay data, deduplicated across
   sources by title, company and location.
2. **Full descriptions for skills:** a capped second tool (e.g. TheirStack's free tier) that the model
   calls when the snippets are too thin.
3. **Search-plan approval:** a second `interrupt` so the user can edit titles or location before fetching.
4. **Long-term memory:** a LangGraph `Store` to remember preferences such as currency across runs.
5. **Persistence and deployment:** a SQLite/Postgres checkpointer so paused runs survive restarts, and a
   hosted deployment.
6. **Evaluation:** a fixed set of requests with hand-checked expectations (pause or not, relevance
   precision) to catch prompt regressions.
