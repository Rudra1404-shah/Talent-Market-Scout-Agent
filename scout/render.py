"""Render a MarketBrief as readable Markdown."""

from __future__ import annotations

from .schemas import MarketBrief

_BADGE = {"High": "🟢 High", "Medium": "🟡 Medium", "Low": "⚪ Low"}


def to_markdown(brief: MarketBrief) -> str:
    rec = brief.recommendations
    notes = brief.run_notes
    lines = [
        f"# Talent market brief: {brief.role}, {brief.location}",
        f"_Generated {brief.generated_at:%Y-%m-%d %H:%M} UTC from {notes.postings_analysed} postings "
        f"({', '.join(notes.sources) or 'no sources'})_",
        "",
        "## Summary",
        brief.summary,
        "",
        f"## Hiring outlook: **{brief.hiring_outlook.rating}**",
        brief.hiring_outlook.reason,
        "",
        "## Insights",
        "| Finding | Confidence | Postings |",
        "|---|---|---|",
    ]
    lines += [f"| {i.text} | {_BADGE[i.confidence]} | {i.n_postings} |" for i in brief.insights]
    lines += ["", "## Recommendations", f"- **Job title:** {rec.job_title}"]
    if rec.salary_band:
        b = rec.salary_band
        label = "Estimated salary band" if b.basis == "estimated" else "Salary band"
        basis = ("postings with a jobs-board salary estimate" if b.basis == "estimated"
                 else "postings that disclose pay")
        lines.append(f"- **{label} ({b.currency}, annual):** {b.low:,.0f} to {b.high:,.0f} "
                     f"(median {b.median:,.0f}; middle 50% of {b.n_postings} {basis}; "
                     f"{_BADGE[b.confidence]} confidence)")
        if b.basis == "estimated":
            lines.append(f"  - _{b.note}_")
    else:
        lines.append("- **Salary band:** not enough postings disclose pay to recommend one")
    lines.append(f"- **Lead the job description with:** {', '.join(rec.lead_skills) or 'n/a'}")

    lines += ["", "## Run notes"]
    if notes.clarifications:
        lines.append("**Questions asked**")
        lines += [f"- Q: {c.question}  \n  A: {c.answer}" for c in notes.clarifications]
    else:
        lines.append("- No clarifying questions were needed.")
    lines += [
        f"- Postings fetched: {notes.postings_fetched}; analysed as relevant: {notes.postings_analysed}",
        f"- Search broadened: {notes.broaden_retries} time(s)",
    ]
    if notes.assumptions:
        lines.append("**Assumptions**")
        lines += [f"- {a}" for a in notes.assumptions]
    if notes.warnings:
        lines.append("**Warnings**")
        lines += [f"- {w}" for w in notes.warnings]
    return "\n".join(lines) + "\n"
