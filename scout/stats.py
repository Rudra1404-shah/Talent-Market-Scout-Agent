"""Every number in the brief is computed here, in plain Python, from the postings.

The LLM never does arithmetic: it reads these figures (as numbered "facts") and writes
the narrative around them. That keeps every number traceable to real postings.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable

from .salary import annual_estimate, annual_midpoint
from .schemas import Confidence, Posting

# Confidence thresholds on the number of postings behind a finding.
#   High   >= 30: enough postings that one employer or a few odd ads cannot swing the result.
#   Medium >= 10: a real signal, but a handful of postings could shift it.
#   Low    <  10: directional only.
HIGH_MIN, MEDIUM_MIN = 30, 10
CONFIDENCE_RANK = {"Low": 0, "Medium": 1, "High": 2}


def confidence_for(n: int) -> Confidence:
    if n >= HIGH_MIN:
        return "High"
    if n >= MEDIUM_MIN:
        return "Medium"
    return "Low"


# ----------------------------------------------------------------------------- skills

# Spelling variants -> canonical name. Keys are matched after lower-casing and
# stripping spaces, dots and hyphens.
SKILL_ALIASES: dict[str, str] = {
    "postgres": "PostgreSQL", "postgresql": "PostgreSQL", "psql": "PostgreSQL",
    "js": "JavaScript", "javascript": "JavaScript", "ts": "TypeScript", "typescript": "TypeScript",
    "nodejs": "Node.js", "node": "Node.js", "reactjs": "React", "react": "React",
    "msexcel": "Excel", "excel": "Excel", "advancedexcel": "Excel", "microsoftexcel": "Excel",
    "powerbi": "Power BI", "mspowerbi": "Power BI", "microsoftpowerbi": "Power BI",
    "tableau": "Tableau", "sql": "SQL", "mysql": "MySQL", "mssql": "SQL Server", "sqlserver": "SQL Server",
    "python": "Python", "python3": "Python", "golang": "Go", "go": "Go",
    "aws": "AWS", "amazonwebservices": "AWS", "gcp": "Google Cloud", "googlecloud": "Google Cloud",
    "googlecloudplatform": "Google Cloud", "azure": "Azure", "microsoftazure": "Azure",
    "k8s": "Kubernetes", "kubernetes": "Kubernetes", "docker": "Docker",
    "ml": "Machine Learning", "machinelearning": "Machine Learning",
    "ai": "AI", "artificialintelligence": "AI", "genai": "Generative AI", "generativeai": "Generative AI",
    "autocad": "AutoCAD", "solidworks": "SolidWorks", "cicd": "CI/CD",
    "c++": "C++", "cpp": "C++", "c#": "C#", "csharp": "C#", "dotnet": ".NET",
}
_SKILL_KEY_RE = re.compile(r"[\s.\-_/]+")


def canonical_skill(name: str) -> str | None:
    name = name.strip()
    if not name or len(name) > 40:
        return None
    key = _SKILL_KEY_RE.sub("", name.lower())
    return SKILL_ALIASES.get(key, name)


def skill_counts(analysis: dict[str, dict[str, Any]], relevant_ids: Iterable[str]) -> Counter:
    """Count each skill at most once per posting, after merging spelling variants."""
    counts: Counter = Counter()
    for pid in relevant_ids:
        skills = {canonical_skill(s) for s in analysis.get(pid, {}).get("skills", [])}
        counts.update(s for s in skills if s)
    return counts


# ----------------------------------------------------------------------------- main

def _quantiles(values: list[float]) -> tuple[float, float, float]:
    if len(values) == 1:
        return values[0], values[0], values[0]
    q1, q2, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return q1, q2, q3


def _drop_outliers(values: list[float]) -> tuple[list[float], int]:
    """Drop extreme values (beyond 3x IQR) once there are enough points to judge."""
    if len(values) < 8:
        return values, 0
    q1, _, q3 = _quantiles(values)
    iqr = q3 - q1
    lo, hi = q1 - 3 * iqr, q3 + 3 * iqr
    kept = [v for v in values if lo <= v <= hi]
    return kept, len(values) - len(kept)


def _pay_summary(postings: list[Posting], annualise, currency: str | None) -> dict[str, Any]:
    """Quartiles of annualised pay for the postings `annualise` returns a value for."""
    points: list[tuple[str, float]] = []
    inferred: Counter = Counter()
    other_currency = 0
    for p in postings:
        mid = annualise(p)
        if mid is None:
            continue
        if currency and p.currency and p.currency != currency:
            other_currency += 1
            continue
        value, period, was_inferred = mid
        if was_inferred:
            inferred[period] += 1
        points.append((p.id, value))
    kept, dropped = _drop_outliers([v for _, v in points])
    kept_set = set(kept)
    summary: dict[str, Any] = {
        "count": len(points),
        "outliers_dropped": dropped,
        "other_currency_skipped": other_currency,
        "periods_inferred": dict(inferred),
        "evidence_ids": [pid for pid, v in points if v in kept_set][:10],
    }
    if kept:
        p25, med, p75 = _quantiles(sorted(kept))
        summary.update(p25=round(p25), median=round(med), p75=round(p75), n=len(kept))
    return summary


def compute_stats(postings: list[Posting], analysis: dict[str, dict[str, Any]],
                  currency: str | None, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    relevant = [p for p in postings if analysis.get(p.id, {}).get("relevant", True)]
    n = len(relevant)
    ids = [p.id for p in relevant]

    # Demand and recency
    ages = [(now - p.posted_at).days for p in relevant if p.posted_at]
    recency = {
        "with_date": len(ages),
        "last_7_days": sum(a <= 7 for a in ages),
        "last_30_days": sum(a <= 30 for a in ages),
        "median_age_days": statistics.median(ages) if ages else None,
    }
    employer_counter = Counter(p.company for p in relevant if p.company)
    employers = [{"name": c, "postings": k} for c, k in employer_counter.most_common(10)]
    titles = [{"title": t, "postings": k} for t, k in Counter(p.title for p in relevant).most_common(8)]

    # Compensation (one currency, annual). Disclosed pay and the jobs board's estimates
    # are summarised separately and never mixed.
    disclosed = _pay_summary(relevant, annual_midpoint, currency)
    estimated = _pay_summary(relevant, annual_estimate, currency)
    salary: dict[str, Any] = {
        "currency": currency,
        "period": "annual",
        "disclosed": disclosed["count"],
        "disclosure_share": round(disclosed["count"] / n, 3) if n else 0.0,
        "outliers_dropped": disclosed["outliers_dropped"],
        "other_currency_skipped": disclosed["other_currency_skipped"],
        "periods_inferred": disclosed["periods_inferred"],
        "evidence_ids": disclosed["evidence_ids"],
        **{k: disclosed[k] for k in ("p25", "median", "p75", "n") if k in disclosed},
        "estimated": {**estimated, "share": round(estimated["count"] / n, 3) if n else 0.0},
    }

    # Skills
    sk = skill_counts(analysis, ids)
    skills = [{"skill": s, "postings": k, "share": round(k / n, 3)} for s, k in sk.most_common(15)] if n else []
    skill_evidence = {
        s["skill"]: [pid for pid in ids
                     if s["skill"] in {canonical_skill(x) for x in analysis.get(pid, {}).get("skills", [])}][:5]
        for s in skills[:8]
    }

    return {
        "relevant_postings": n,
        "relevant_ids_sample": ids[:10],
        "sources": sorted({p.source for p in relevant}),
        "recency": recency,
        "top_employers": employers,
        "distinct_employers": len(employer_counter),
        "top_titles": titles,
        "salary": salary,
        "skills": skills,
        "skill_evidence": skill_evidence,
    }


# ----------------------------------------------------------------------------- facts

def build_facts(stats: dict[str, Any], location: str) -> list[dict[str, Any]]:
    """Turn stats into numbered facts the LLM may cite. Each carries its own n and confidence."""
    facts: list[dict[str, Any]] = []
    n = stats["relevant_postings"]

    def add(text: str, n_postings: int, evidence: list[str], cap: Confidence | None = None) -> None:
        conf = confidence_for(n_postings)
        if cap and CONFIDENCE_RANK[conf] > CONFIDENCE_RANK[cap]:
            conf = cap
        facts.append({"id": f"F{len(facts) + 1}", "text": text, "n_postings": n_postings,
                      "confidence": conf, "evidence_ids": evidence[:5]})

    market = stats.get("market_size") or {}
    totals = {t: k for t, k in (market.get("totals") or {}).items() if k}
    if totals:
        listed = "; ".join(f"'{t}': {k}" for t, k in sorted(totals.items(), key=lambda x: -x[1]))
        where = "in the title" if market.get("title_only", True) else "in the title or description"
        add(f"The jobs board lists these matches ({where}, last {market.get('max_days_old')} days, "
            f"before de-duplication and relevance checks): {listed}.",
            max(totals.values()), stats["relevant_ids_sample"])
    rec = stats["recency"]
    add(f"{n} relevant postings found for {location}; {rec['last_7_days']} posted in the last 7 days, "
        f"{rec['last_30_days']} in the last 30 days (median age {rec['median_age_days']} days).",
        n, stats["relevant_ids_sample"])
    if stats["top_employers"]:
        top = ", ".join(f"{e['name']} ({e['postings']})" for e in stats["top_employers"][:5])
        add(f"{stats['distinct_employers']} distinct employers are hiring; the most active are {top}.", n,
            stats["relevant_ids_sample"])
    sal = stats["salary"]
    add(f"{sal['disclosed']} of {n} postings ({sal['disclosure_share']:.0%}) disclose pay "
        "(salaries estimated by the jobs board are excluded).", n, sal["evidence_ids"])
    if sal.get("n"):
        add(f"Disclosed annual pay ({sal['currency']}): median {sal['median']:,}, middle 50% "
            f"{sal['p25']:,} to {sal['p75']:,}.", sal["n"], sal["evidence_ids"])
    est = sal.get("estimated") or {}
    if est.get("n"):
        # A model estimate is never "safe to share" evidence: capped at Medium.
        add(f"ESTIMATED annual pay from the jobs board's salary model, for {est['n']} postings that do not "
            f"disclose pay ({sal['currency']}): median {est['median']:,}, middle 50% {est['p25']:,} to "
            f"{est['p75']:,}. These are estimates, not employer-published figures.",
            est["n"], est["evidence_ids"], cap="Medium")
    for s in stats["skills"][:8]:
        add(f"'{s['skill']}' is requested in {s['postings']} of {n} postings ({s['share']:.0%}).",
            s["postings"], stats["skill_evidence"].get(s["skill"], []))
    return facts
