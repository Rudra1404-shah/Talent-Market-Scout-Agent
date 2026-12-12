"""Offline fakes: a scripted LLM and a fake jobs client, so the whole graph runs without keys."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from langchain_core.messages import AIMessage

from scout import llm as llm_module
from scout import tools as tools_module
from scout.schemas import (BatchAnalysis, BriefDraft, ClarityAssessment, HiringRequest, PostingAnalysis,
                           Posting, SearchPlan)
from scout.sources.adzuna import AdzunaError


class FakeJobsClient:
    def __init__(self, per_title: int = 40, fail: bool = False):
        self.per_title = per_title
        self.fail = fail
        self.hide_pay = False      # True: no posting discloses pay (only estimates exist)
        self.calls: list[dict] = []

    def search(self, title, location, country, max_days_old=30, limit=100, title_only=True):
        self.calls.append(dict(title=title, location=location, country=country,
                               max_days_old=max_days_old, title_only=title_only))
        if self.fail:
            raise AdzunaError("HTTP 429: rate limited")
        now = datetime.now(timezone.utc)
        out = []
        for i in range(min(self.per_title, limit)):
            disclosed = i % 2 == 0
            out.append(Posting(
                id=f"adzuna:{title}-{i}", source="adzuna", url=f"https://example.test/{i}",
                title=title if i % 10 else f"Senior {title}", company=f"Company {i}",
                location=location, posted_at=now - timedelta(days=i % 40),
                description=f"We need SQL, Python and postgres for this {title} role",
                salary_min=(600_000 + i * 10_000) if disclosed else None,
                salary_max=(900_000 + i * 10_000) if disclosed else None,
                salary_estimated_min=None if disclosed else 500_000,
                salary_estimated_max=None if disclosed else 700_000,
                currency="INR", salary_disclosed=disclosed and not self.hide_pay))
        return out, len(out)


class _Structured:
    def __init__(self, parent, schema):
        self.parent, self.schema = parent, schema

    def invoke(self, messages):
        self.parent.structured_calls.append(self.schema.__name__)
        return self.parent.handlers[self.schema](messages)


class _Bound:
    def __init__(self, parent):
        self.parent = parent

    def invoke(self, messages):
        plan = json.loads(messages[-1].content.split("\n", 1)[1])
        if self.parent.skip_tool_calls:
            return AIMessage(content="I will search now.")
        return AIMessage(content="", tool_calls=[
            {"name": "search_jobs", "id": f"call_{i}", "type": "tool_call",
             "args": {"title": t, "location": plan["location"], "country_code": plan["country_code"],
                      "max_days_old": plan["max_days_old"], "limit": plan["target_postings"], "title_only": plan["title_only"]}}
            for i, t in enumerate(plan["title_variants"])])


class FakeLLM:
    """Answers each structured-output schema with a scripted function."""

    def __init__(self, ambiguous: bool = False):
        self.structured_calls: list[str] = []
        self.skip_tool_calls = False
        self.ambiguous = ambiguous
        self.handlers = {
            ClarityAssessment: self._clarity,
            SearchPlan: lambda m: SearchPlan(title_variants=["Data Analyst", "Business Data Analyst"],
                                             location="Bangalore", country_code="in", max_days_old=30,
                                             target_postings=120, rationale="test"),
            BatchAnalysis: self._analyse,
            BriefDraft: lambda m: BriefDraft(
                summary="Demand is solid.", recommended_title="Data Analyst", lead_skills=["postgres", "SQL", "Cobol"],
                outlook="Competitive", outlook_reason="Many employers.",
                insights=[{"text": "Lots of postings.", "fact_ids": ["F1"]},
                          {"text": "Pay is decent.", "fact_ids": ["F4", "F99"]},
                          {"text": "Invented.", "fact_ids": ["F99"]}]),
        }

    def _clarity(self, messages):
        ctx = json.loads(messages[-1].content)
        answered = bool(ctx["clarifications_so_far"])
        clear = not self.ambiguous or answered
        return ClarityAssessment(
            is_clear=clear,
            questions=[] if clear else ["Which kind of engineer?", "Whole state or one city?"],
            request=HiringRequest(role="Data Analyst", location="Bangalore", country_code="in"))

    def _analyse(self, messages):
        items = json.loads(messages[-1].content)
        return BatchAnalysis(postings=[PostingAnalysis(id=it["id"], relevant=True,
                                                       skills=["SQL", "Python", "Postgres", "PostgreSQL"])
                                       for it in items])

    # LangChain-like surface used by the nodes
    def with_structured_output(self, schema, method=None):
        return _Structured(self, schema)

    def bind_tools(self, tools):
        return _Bound(self)


@pytest.fixture
def fake_llm():
    fake = FakeLLM()
    llm_module.set_llm_factory(lambda strong: fake)
    yield fake


@pytest.fixture
def jobs():
    client = FakeJobsClient()
    tools_module.set_client(client)
    yield client
    tools_module.set_client(None)
