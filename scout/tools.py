"""LangChain tools the model can call. Postings travel as the tool's artifact so the
model only reads a short summary, while the graph receives the full structured data."""

from __future__ import annotations

from collections import Counter

from langchain_core.tools import tool

from .sources.adzuna import AdzunaClient, AdzunaError

_client: AdzunaClient | None = None


def get_client() -> AdzunaClient:
    global _client
    if _client is None:
        _client = AdzunaClient()
    return _client


def set_client(client) -> None:
    """Swap the jobs client (used by tests)."""
    global _client
    _client = client


@tool(response_format="content_and_artifact")
def search_jobs(title: str, location: str, country_code: str,
                max_days_old: int = 30, limit: int = 100, title_only: bool = True):
    """Search live job postings on Adzuna.

    Args:
        title: Job title to search for, e.g. "Data Analyst".
        location: City, region or country name, e.g. "Bangalore" or "Texas". Use "" for the whole country.
        country_code: Two-letter country code, lowercase, e.g. "in", "us", "gb".
        max_days_old: Only return postings from the last N days (1-120).
        limit: Maximum postings to return (up to 200).
        title_only: True matches the title only (precise); False also matches description text (broader).
    """
    try:
        postings, total = get_client().search(
            title=title, location=location, country=country_code,
            max_days_old=max(1, min(max_days_old, 120)), limit=max(1, min(limit, 200)),
            title_only=title_only,
        )
    except AdzunaError as exc:
        return f"ERROR: {exc}", {"postings": [], "error": str(exc), "query": title}

    top_titles = ", ".join(t for t, _ in Counter(p.title for p in postings).most_common(5))
    summary = (f"'{title}' in '{location or country_code}': returned {len(postings)} postings "
               f"(Adzuna reports {total} matching). Common titles: {top_titles or 'none'}.")
    artifact = {"postings": [p.model_dump(mode="json") for p in postings], "total": total, "query": title}
    return summary, artifact


TOOLS = [search_jobs]
