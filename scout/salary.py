"""Salary normalisation: put every disclosed salary on one annual scale in one currency.

Jobs APIs mix hourly, monthly and annual figures without always saying which. When the
period is unknown we infer it from the size of the number, per currency, and record that
as an assumption in the run notes.
"""

from __future__ import annotations

from .schemas import Posting, SalaryPeriod

HOURS_PER_YEAR = 2080   # 40 h x 52 weeks
MONTHS_PER_YEAR = 12

# (largest plausible hourly value, largest plausible monthly value) per currency.
# Anything above the monthly ceiling is treated as annual.
_PERIOD_CEILINGS: dict[str, tuple[float, float]] = {
    "USD": (200, 15_000), "CAD": (250, 18_000), "AUD": (250, 18_000), "NZD": (250, 18_000),
    "GBP": (150, 12_000), "EUR": (150, 12_000), "CHF": (200, 18_000), "SGD": (250, 20_000),
    "INR": (5_000, 400_000), "BRL": (400, 40_000), "MXN": (2_000, 120_000),
    "PLN": (500, 40_000), "ZAR": (2_000, 150_000),
}
_DEFAULT_CEILINGS = (200, 15_000)


def infer_period(value: float, currency: str | None) -> SalaryPeriod:
    hourly_max, monthly_max = _PERIOD_CEILINGS.get((currency or "").upper(), _DEFAULT_CEILINGS)
    if value <= hourly_max:
        return "hourly"
    if value <= monthly_max:
        return "monthly"
    return "annual"


def to_annual(value: float, period: SalaryPeriod) -> float:
    if period == "hourly":
        return value * HOURS_PER_YEAR
    if period == "monthly":
        return value * MONTHS_PER_YEAR
    return value


def annual_midpoint(p: Posting) -> tuple[float, SalaryPeriod, bool] | None:
    """Annualised midpoint of a disclosed salary.

    Returns (annual_value, period_used, period_was_inferred), or None if the posting
    does not disclose pay.
    """
    if not p.salary_disclosed:
        return None
    return _annualise((p.salary_min, p.salary_max), p.currency, p.salary_period)


def annual_estimate(p: Posting) -> tuple[float, SalaryPeriod, bool] | None:
    """Annualised midpoint of the jobs board's salary estimate, for postings that do not disclose pay."""
    if p.salary_disclosed:
        return None
    return _annualise((p.salary_estimated_min, p.salary_estimated_max), p.currency, "unknown")


def _annualise(bounds: tuple[float | None, float | None], currency: str | None,
               period: SalaryPeriod) -> tuple[float, SalaryPeriod, bool] | None:
    values = [v for v in bounds if v and v > 0]
    if not values:
        return None
    mid = sum(values) / len(values)
    inferred = period == "unknown"
    used = infer_period(mid, currency) if inferred else period
    return to_annual(mid, used), used, inferred
