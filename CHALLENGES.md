# Challenges faced while building

The problems I hit while building the agent, what caused each one, and how I fixed it.
Problems I have not fixed are in the README under "Known limitations".

## 1. Too many LLM calls at once (rate-limit risk)

**Problem.** Analysis fans out one `analyse_batch` task per batch of 25 postings with LangGraph's
`Send` API, and by default every task starts at the same moment. A broad search such as "Software
Engineer, United States" can reach 5 title variants × 200 postings, which is about 40 GPT calls in
the same second. On a low OpenAI usage tier those calls return 429 errors. A failed batch is
kept as "relevant, no skills" with a warning, so the run does not crash, but the skill counts get
quietly weaker.

**Fix.** I added a `max_concurrency` setting (default 6, in `scout/config.py`) and passed it in the
run config of both the command line (`scout/__main__.py`) and the web app (`scout/web/runs.py`).
LangGraph now runs at most 6 batches at a time, and the rest wait in a queue. Broad searches take a
little longer, but they no longer flood the API.

## 2. A test that could not fail the way it claimed

**Problem.** `test_failed_batch_is_kept_and_reported` makes one batch fail to check that the run
survives and reports it. It looked for the posting id `"Data Analyst-0"`, but real ids are prefixed
(`adzuna:...`), so that condition never matched. A second, looser condition did match, but it failed
two batches instead of one, so the test did not check what its name said.

**Fix.** I kept only the condition that matches the real id format (`':Data Analyst-0"'`), so exactly
one batch fails and the test checks the intended behaviour.

## 3. The API key showed up in logs

**Problem.** Adzuna takes its key as a URL query parameter, and the HTTP client logs every request
URL at INFO level, so the `app_key` was printed in the console output.

**Fix.** `config.quiet_http_logs()` turns those loggers down, and every entry point calls it. The key
was never committed, but I am rotating it to be safe.

## 4. Ambiguous place names

**Problem.** After the clarifying question, "Austin" sometimes resolved to Austin, Arkansas.

**Fix.** The search-plan prompt now adds the state to US city names ("Austin, Texas").

## 5. The model split the posting target across title variants

**Problem.** Given a target of 100 postings and 4 title variants, GPT asked for 25 per title,
which cut the results sharply.

**Fix.** Each tool call now asks for the full target. Deduplication handles the overlap between
titles.

## 6. The relevance check was too strict

**Problem.** My first relevance prompt rejected 37 of 81 title-matched postings, far too many.

**Fix.** The rule is now "same occupation; when unsure, mark relevant". Rejected postings are
counted and listed in the run notes so the decision is visible.

## 7. Thin and mixed salary data

**Problem.** Few postings disclose pay (8% in Bangalore), periods are often missing (hourly, monthly
or annual), and Adzuna adds its own *estimated* salaries, which look like real ones. Adzuna gives no
estimates at all for India.

**Fix.** Estimated salaries are stored separately and never counted as disclosed pay. When the
period is missing it is inferred from the amount (hourly × 2080, monthly × 12), and the brief says so.
The salary band uses disclosed pay when at least 5 postings publish it. Otherwise it uses the
estimates, labelled "Estimated" and capped at Medium confidence. With neither, no band is
recommended.

## 8. Short job descriptions limit the skills analysis

**Problem.** Adzuna returns only about 500 characters of each description, so many skills never
appear in the text. Skill shares are understated: SQL appears in only 7% of Data Analyst postings.

**Not solved.** I chose to be honest about it rather than guess: each skill insight carries its own
posting count and confidence tag, and the limitation is in the README. A second source with full
descriptions is the next step.

## 9. Keeping numbers traceable

**Problem.** The brief must be specific, and every number must trace back to real postings. An LLM
asked to write numbers can round them or make them up.

**Fix.** Every number is computed in Python (`scout/stats.py`) and turned into numbered facts. The
LLM writes the narrative and cites fact ids. Python then attaches the counts, confidence and evidence
links, and drops any insight that cites no real fact.
