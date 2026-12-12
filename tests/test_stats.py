"""Unit tests for the Python-side numbers."""

from __future__ import annotations

from datetime import datetime, timezone

from scout.nodes import title_matches
from scout.salary import annual_midpoint, infer_period
from scout.schemas import Posting
from scout.stats import canonical_skill, compute_stats, confidence_for, skill_counts


def _p(i, **kw):
    base = dict(id=f"x:{i}", source="adzuna", url="u", title="Data Analyst", company=f"C{i % 3}",
                posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc), currency="USD")
    base.update(kw)
    return Posting(**base)


def test_period_inference_per_currency():
    assert infer_period(35, "USD") == "hourly"
    assert infer_period(6_000, "USD") == "monthly"
    assert infer_period(85_000, "USD") == "annual"
    assert infer_period(60_000, "INR") == "monthly"
    assert infer_period(1_200_000, "INR") == "annual"


def test_predicted_salary_is_not_disclosed():
    p = _p(1, salary_min=50_000, salary_max=70_000, salary_disclosed=False)
    assert annual_midpoint(p) is None
    hourly = _p(2, salary_min=30, salary_max=40, salary_disclosed=True)
    assert annual_midpoint(hourly)[0] == 35 * 2080


def test_skill_variants_merge_and_count_once_per_posting():
    assert canonical_skill("Postgres") == canonical_skill("PostgreSQL") == "PostgreSQL"
    assert canonical_skill("Power-BI") == "Power BI"
    analysis = {"a": {"skills": ["Postgres", "PostgreSQL", "SQL"]}, "b": {"skills": ["postgres"]}}
    counts = skill_counts(analysis, ["a", "b"])
    assert counts["PostgreSQL"] == 2 and counts["SQL"] == 1


def test_compute_stats_salary_and_disclosure():
    postings = [_p(i, salary_min=80_000 + i * 1000, salary_max=100_000 + i * 1000, salary_disclosed=i < 10)
                for i in range(20)]
    stats = compute_stats(postings, {}, "USD", now=datetime(2026, 12, 12, tzinfo=timezone.utc))
    assert stats["relevant_postings"] == 20
    assert stats["salary"]["disclosed"] == 10
    assert stats["salary"]["disclosure_share"] == 0.5
    assert stats["salary"]["p25"] < stats["salary"]["median"] < stats["salary"]["p75"]
    assert stats["recency"]["last_30_days"] == 20


def test_irrelevant_postings_excluded():
    postings = [_p(1), _p(2)]
    stats = compute_stats(postings, {"x:1": {"relevant": False, "skills": []}}, "USD")
    assert stats["relevant_postings"] == 1


def test_confidence_thresholds():
    assert confidence_for(45) == "High"
    assert confidence_for(12) == "Medium"
    assert confidence_for(3) == "Low"


def test_title_prefilter():
    assert title_matches("Senior Data Analyst - SQL", ["Data Analyst"])
    assert not title_matches("Data Engineer", ["Data Analyst"])
    assert title_matches("Software Engineer II", ["Software Engineer"])
