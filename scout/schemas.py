"""Pydantic models: job postings, LLM structured outputs, and the final market brief."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Confidence = Literal["High", "Medium", "Low"]
Outlook = Literal["Favourable", "Competitive", "Hard to fill"]
SalaryPeriod = Literal["annual", "monthly", "hourly", "unknown"]


# --------------------------------------------------------------------------- postings

class Posting(BaseModel):
    """One job posting, normalised from any source."""

    id: str = Field(description="Source-prefixed id, e.g. 'adzuna:123'")
    source: str
    url: str
    title: str
    company: str | None = None
    location: str | None = None
    posted_at: datetime | None = None
    description: str = ""
    salary_min: float | None = None
    salary_max: float | None = None
    currency: str | None = None
    salary_period: SalaryPeriod = "unknown"
    # True only when the employer published the pay. Adzuna estimates salaries for
    # many postings (salary_is_predicted=1); those count as NOT disclosed.
    salary_disclosed: bool = False
    # The jobs board's own model estimate for postings that do not disclose pay. Kept
    # apart from salary_min/max so estimated pay is never reported as disclosed pay.
    salary_estimated_min: float | None = None
    salary_estimated_max: float | None = None


# --------------------------------------------------------------------------- LLM outputs

class HiringRequest(BaseModel):
    """The request after the agent has read and normalised it."""

    role: str = Field(description="Specific job title, e.g. 'Software Engineer' rather than 'Engineer'")
    location: str = Field(description="City, region or country as the user means it")
    country_code: str = Field(description="ISO 3166-1 alpha-2 code, lowercase, e.g. 'in', 'us'")
    seniority: str | None = Field(default=None, description="e.g. junior, mid, senior; null if not given")
    work_mode: Literal["remote", "hybrid", "on-site", "any"] = "any"
    currency: str | None = Field(default=None, description="Currency the user asked for, if any")


class ClarityAssessment(BaseModel):
    """Output of the 'Request clear?' decision."""

    is_clear: bool = Field(description="True if a useful job search can be run without asking anything")
    questions: list[str] = Field(
        default_factory=list, max_length=3,
        description="1-3 short, targeted questions when not clear; empty when clear",
    )
    request: HiringRequest = Field(description="Best current interpretation of the request")
    assumptions: list[str] = Field(
        default_factory=list,
        description="Assumptions made to fill gaps (always fill this if you proceed despite ambiguity)",
    )


class SearchPlan(BaseModel):
    title_variants: list[str] = Field(min_length=1, max_length=5, description="Job titles to search, most specific first")
    location: str = Field(description="Location string to pass to the jobs API ('where')")
    country_code: str
    max_days_old: int = Field(ge=1, le=120, description="Only postings from the last N days")
    target_postings: int = Field(ge=10, le=500)
    title_only: bool = Field(default=True, description="Match titles only (precise) or also descriptions (broad)")
    rationale: str = Field(description="One sentence on why this plan")


class PostingAnalysis(BaseModel):
    id: str
    relevant: bool = Field(description="Is this posting actually for the requested role?")
    skills: list[str] = Field(default_factory=list, description="Skills/tools explicitly requested, canonical names")


class BatchAnalysis(BaseModel):
    postings: list[PostingAnalysis]


# --------------------------------------------------------------------------- brief

class Insight(BaseModel):
    text: str
    confidence: Confidence
    n_postings: int = Field(description="Postings this finding is based on")
    evidence_ids: list[str] = Field(default_factory=list, description="Sample of posting ids backing it")


class SalaryBand(BaseModel):
    basis: Literal["disclosed", "estimated"] = Field(
        description="'disclosed' = pay published by employers; 'estimated' = the jobs board's salary model")
    currency: str
    period: Literal["annual"] = "annual"
    low: float = Field(description="25th percentile")
    median: float
    high: float = Field(description="75th percentile")
    n_postings: int
    confidence: Confidence
    note: str = ""


class Recommendations(BaseModel):
    job_title: str
    salary_band: SalaryBand | None = Field(description="Null when too few postings disclose pay")
    lead_skills: list[str]


class HiringOutlook(BaseModel):
    rating: Outlook
    reason: str


class ClarificationQA(BaseModel):
    question: str
    answer: str


class RunNotes(BaseModel):
    clarifications: list[ClarificationQA]
    postings_fetched: int
    postings_analysed: int
    broaden_retries: int
    sources: list[str]
    assumptions: list[str]
    warnings: list[str]


class MarketBrief(BaseModel):
    role: str
    location: str
    generated_at: datetime
    summary: str
    insights: list[Insight]
    recommendations: Recommendations
    hiring_outlook: HiringOutlook
    run_notes: RunNotes


class BriefInsightDraft(BaseModel):
    text: str = Field(description="One specific finding, quoting the numbers from the facts it cites")
    fact_ids: list[str] = Field(min_length=1, description="Ids of the facts (e.g. 'F3') this finding is based on")


class BriefDraft(BaseModel):
    """What the LLM writes. Numbers, confidence and evidence are attached in Python from the cited facts."""

    summary: str = Field(description="2-3 sentences on the market for this role and location")
    insights: list[BriefInsightDraft] = Field(min_length=1, max_length=7)
    recommended_title: str
    lead_skills: list[str] = Field(default_factory=list, max_length=6,
                                   description="Chosen only from the skills in the facts; empty if there are none")
    outlook: Outlook
    outlook_reason: str = Field(description="One line")
