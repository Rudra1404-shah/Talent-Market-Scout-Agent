"""Adzuna Jobs API client: https://developer.adzuna.com/docs/search

Handles pagination, timeouts, rate limits (HTTP 429) and server errors with
exponential backoff, and caches every page on disk.
"""

from __future__ import annotations

import logging
import math
import re
import time
from datetime import datetime

import httpx

from ..cache import DiskCache
from ..config import ADZUNA_COUNTRIES, settings
from ..schemas import Posting

log = logging.getLogger(__name__)

BASE_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
MAX_PER_PAGE = 50
MAX_PAGES = 4               # per title variant, keeps one search at <= 200 postings
RETRYABLE = {429, 500, 502, 503, 504}
_TAG_RE = re.compile(r"<[^>]+>")


class AdzunaError(RuntimeError):
    """Raised when Adzuna cannot be reached or rejects the request after retries."""


class AdzunaClient:
    def __init__(self, app_id: str | None = None, app_key: str | None = None,
                 cache: DiskCache | None = None, max_retries: int = 3, timeout: float = 15.0):
        self.app_id = app_id or settings.adzuna_app_id
        self.app_key = app_key or settings.adzuna_app_key
        self.cache = cache or DiskCache(settings.cache_dir)
        self.max_retries = max_retries
        self.timeout = timeout

    # ------------------------------------------------------------------ public

    def search(self, title: str, location: str, country: str, max_days_old: int = 30,
               limit: int = 100, title_only: bool = True) -> tuple[list[Posting], int]:
        """Search postings. Returns (postings, total_count_reported_by_adzuna)."""
        country = country.lower()
        if country not in ADZUNA_COUNTRIES:
            raise AdzunaError(f"Adzuna does not cover country '{country}'. Supported: {sorted(ADZUNA_COUNTRIES)}")
        if not (self.app_id and self.app_key):
            raise AdzunaError("ADZUNA_APP_ID / ADZUNA_APP_KEY are not set (see .env.example)")

        pages = min(MAX_PAGES, max(1, math.ceil(limit / MAX_PER_PAGE)))
        postings: list[Posting] = []
        total = 0
        for page in range(1, pages + 1):
            params = {
                "results_per_page": MAX_PER_PAGE,
                "max_days_old": max_days_old,
                "where": location,
                "sort_by": "relevance",
                ("title_only" if title_only else "what"): title,
            }
            data = self._get_page(country, page, params)
            total = int(data.get("count") or 0)
            results = data.get("results") or []
            postings.extend(self._to_posting(r, country) for r in results)
            if len(results) < MAX_PER_PAGE or len(postings) >= limit:
                break
        return postings[:limit], total

    # ------------------------------------------------------------------ internals

    def _get_page(self, country: str, page: int, params: dict) -> dict:
        cache_key = {"country": country, "page": page, **params}
        cached = self.cache.get("adzuna", cache_key)
        if cached is not None:
            return cached

        url = BASE_URL.format(country=country, page=page)
        query = {"app_id": self.app_id, "app_key": self.app_key, "content-type": "application/json", **params}
        last_error = "unknown error"
        for attempt in range(self.max_retries + 1):
            try:
                resp = httpx.get(url, params=query, timeout=self.timeout)
            except httpx.HTTPError as exc:          # timeouts, connection errors
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                if resp.status_code == 200:
                    data = resp.json()
                    self.cache.set("adzuna", cache_key, data)
                    return data
                last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
                if resp.status_code not in RETRYABLE:
                    break
            if attempt < self.max_retries:
                wait = 2 ** attempt
                log.warning("Adzuna request failed (%s); retrying in %ss", last_error, wait)
                time.sleep(wait)
        raise AdzunaError(f"Adzuna request failed: {last_error}")

    @staticmethod
    def _to_posting(r: dict, country: str) -> Posting:
        smin = float(r["salary_min"]) if r.get("salary_min") else None
        smax = float(r["salary_max"]) if r.get("salary_max") else None
        predicted = str(r.get("salary_is_predicted", "0")) == "1"
        disclosed = bool((smin or smax) and not predicted)
        created = r.get("created")
        try:
            posted_at = datetime.fromisoformat(created.replace("Z", "+00:00")) if created else None
        except ValueError:
            posted_at = None
        return Posting(
            id=f"adzuna:{r.get('id')}",
            source="adzuna",
            url=r.get("redirect_url") or "",
            title=_clean(r.get("title") or ""),
            company=_clean((r.get("company") or {}).get("display_name") or "") or None,
            location=(r.get("location") or {}).get("display_name"),
            posted_at=posted_at,
            description=_clean(r.get("description") or ""),
            salary_min=smin if disclosed else None,
            salary_max=smax if disclosed else None,
            currency=ADZUNA_COUNTRIES.get(country),
            salary_period="unknown",
            salary_disclosed=disclosed,
            salary_estimated_min=smin if predicted else None,
            salary_estimated_max=smax if predicted else None,
        )


def _clean(text: str) -> str:
    return " ".join(_TAG_RE.sub("", text).split())
