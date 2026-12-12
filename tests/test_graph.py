"""End-to-end graph runs with the offline fakes."""

from __future__ import annotations

import uuid

from langgraph.types import Command

from scout.graph import build_graph
from scout.schemas import MarketBrief


def _cfg():
    return {"configurable": {"thread_id": str(uuid.uuid4())}}


def test_clear_request_goes_straight_through(fake_llm, jobs):
    result = build_graph().invoke({"raw_request": {"role": "Data Analyst", "location": "Bangalore"}}, _cfg())
    assert "__interrupt__" not in result
    brief = MarketBrief.model_validate(result["brief"])
    assert brief.run_notes.clarifications == []
    assert brief.run_notes.broaden_retries == 0
    # Insights citing unknown facts are dropped; numbers come from Python.
    assert len(brief.insights) == 2
    assert all(i.n_postings > 0 and i.evidence_ids for i in brief.insights)
    # Spelling variants merged, unknown skills filtered out of the recommendation.
    assert brief.recommendations.lead_skills == ["PostgreSQL", "SQL"]
    assert brief.recommendations.salary_band is not None
    assert brief.recommendations.salary_band.currency == "INR"
    assert "Data Analyst" in result["brief_markdown"]


def test_ambiguous_request_pauses_and_resumes(fake_llm, jobs):
    fake_llm.ambiguous = True
    graph, cfg = build_graph(), _cfg()
    first = graph.invoke({"raw_request": {"role": "Engineer", "location": "Texas"}}, cfg)
    assert "__interrupt__" in first
    questions = first["__interrupt__"][0].value["questions"]
    assert 1 <= len(questions) <= 3

    final = graph.invoke(Command(resume={q: "software, Austin" for q in questions}), cfg)
    brief = MarketBrief.model_validate(final["brief"])
    assert [c.answer for c in brief.run_notes.clarifications] == ["software, Austin"] * len(questions)


def test_too_few_postings_broadens_twice_then_continues(fake_llm, jobs):
    jobs.per_title = 3
    result = build_graph().invoke({"raw_request": {"role": "Data Analyst", "location": "Bangalore"}}, _cfg())
    brief = MarketBrief.model_validate(result["brief"])
    assert brief.run_notes.broaden_retries == 2
    assert jobs.calls[-1]["title_only"] is False          # second broaden also searches descriptions
    assert max(c["max_days_old"] for c in jobs.calls) >= 60
    assert any("broadened" in w for w in brief.run_notes.warnings)
    assert any("only" in w.lower() for w in brief.run_notes.warnings)


def test_api_failure_does_not_crash(fake_llm, jobs):
    jobs.fail = True
    result = build_graph().invoke({"raw_request": {"role": "Data Analyst", "location": "Bangalore"}}, _cfg())
    brief = MarketBrief.model_validate(result["brief"])
    assert brief.run_notes.postings_analysed == 0
    assert brief.recommendations.salary_band is None
    assert any("429" in w for w in brief.run_notes.warnings)


def test_model_skipping_tool_call_falls_back(fake_llm, jobs):
    fake_llm.skip_tool_calls = True
    result = build_graph().invoke({"raw_request": {"role": "Data Analyst", "location": "Bangalore"}}, _cfg())
    assert result["relevant_count"] > 0
    assert jobs.calls


def test_thin_disclosure_uses_labelled_estimated_band(fake_llm, jobs):
    jobs.hide_pay = True
    result = build_graph().invoke({"raw_request": {"role": "Data Analyst", "location": "Bangalore"}}, _cfg())
    band = MarketBrief.model_validate(result["brief"]).recommendations.salary_band
    assert band.basis == "estimated" and band.confidence == "Medium"
    assert "Estimated salary band" in result["brief_markdown"]


def test_large_result_set_is_analysed_in_parallel_batches(fake_llm, jobs):
    jobs.per_title = 120                       # 2 titles x 120 = 240 postings (> 200)
    result = build_graph().invoke({"raw_request": {"role": "Data Analyst", "location": "Bangalore"}}, _cfg())
    assert len(result["postings"]) == 240
    assert fake_llm.structured_calls.count("BatchAnalysis") == 10         # ceil(240 / 25)
    assert set(result["analysis"]) == set(result["postings"])           # every batch merged
    assert MarketBrief.model_validate(result["brief"]).run_notes.postings_analysed == 240


def test_failed_batch_is_kept_and_reported(fake_llm, jobs):
    from scout.schemas import BatchAnalysis
    jobs.per_title = 120
    ok = fake_llm.handlers[BatchAnalysis]

    def flaky(messages):
        if '"Data Analyst-0"' in messages[-1].content or "Data Analyst-0\"" in messages[-1].content:
            raise ValueError("malformed JSON")
        return ok(messages)

    fake_llm.handlers[BatchAnalysis] = flaky
    result = build_graph().invoke({"raw_request": {"role": "Data Analyst", "location": "Bangalore"}}, _cfg())
    brief = MarketBrief.model_validate(result["brief"])
    assert brief.run_notes.postings_analysed == 240
    assert any("failed" in w and "kept them as relevant" in w for w in brief.run_notes.warnings)


def test_rejected_postings_are_reported(fake_llm, jobs):
    from scout.schemas import BatchAnalysis, PostingAnalysis
    import json as _json

    def reject_seniors(messages):
        items = _json.loads(messages[-1].content)
        return BatchAnalysis(postings=[PostingAnalysis(id=i["id"], relevant=not i["title"].startswith("Senior"),
                                                       skills=["SQL"]) for i in items])

    fake_llm.handlers[BatchAnalysis] = reject_seniors
    result = build_graph().invoke({"raw_request": {"role": "Data Analyst", "location": "Bangalore"}}, _cfg())
    brief = MarketBrief.model_validate(result["brief"])
    assert brief.run_notes.postings_analysed < len(result["postings"])
    assert any("judged not relevant" in a and "Senior" in a for a in brief.run_notes.assumptions)


def test_second_broaden_searches_whole_country(fake_llm, jobs):
    jobs.per_title = 2
    build_graph().invoke({"raw_request": {"role": "Data Analyst", "location": "Bangalore"}}, _cfg())
    assert jobs.calls[-1]["location"] == ""                 # last retry widened to the whole country
    assert jobs.calls[0]["location"] == "Bangalore"
