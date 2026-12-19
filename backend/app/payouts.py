"""Dividend quality: payment history, today's yield, how safely it is covered, and how it compares.

History and yields come from Yahoo Finance dividend events (split-adjusted cash per share); coverage
comes from SEC-reported dividends paid, net income and free cash flow. The "market" is the S&P 500
(SPY) and the "industry" is the SPDR sector fund matched from the company's SEC industry (SIC) code.
The projection simply carries today's payment rate forward; it is not an analyst estimate.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

SECTOR_FUNDS = {
    "XLK": "Technology", "XLV": "Health care", "XLF": "Financials", "XLE": "Energy", "XLP": "Consumer staples",
    "XLY": "Consumer discretionary", "XLI": "Industrials", "XLU": "Utilities", "XLB": "Materials",
    "XLRE": "Real estate", "XLC": "Communication services",
}


def sector_fund(sic: Any) -> Optional[str]:
    """SPDR sector fund for an SEC SIC code: a broad match, good enough for a yield benchmark."""
    try:
        s = int(sic)
    except (TypeError, ValueError):
        return None
    rules: List[Tuple[int, int, str]] = [
        (2833, 2836, "XLV"), (3841, 3851, "XLV"), (5122, 5122, "XLV"), (8000, 8099, "XLV"), (6324, 6324, "XLV"),
        (3570, 3579, "XLK"), (3660, 3699, "XLK"), (3670, 3679, "XLK"), (3810, 3839, "XLK"), (7370, 7379, "XLK"),
        (4800, 4899, "XLC"), (2710, 2741, "XLC"), (7810, 7849, "XLC"),
        (1300, 1399, "XLE"), (2900, 2999, "XLE"), (4610, 4619, "XLE"), (4920, 4925, "XLE"),
        (4900, 4999, "XLU"),
        (6798, 6798, "XLRE"), (6500, 6553, "XLRE"),
        (6000, 6799, "XLF"),
        (2000, 2199, "XLP"), (2840, 2844, "XLP"), (5140, 5149, "XLP"), (5400, 5499, "XLP"), (5910, 5912, "XLP"),
        (3710, 3716, "XLY"), (5200, 5999, "XLY"), (7000, 7099, "XLY"), (5800, 5899, "XLY"), (2300, 2399, "XLY"),
        (1000, 1499, "XLB"), (2600, 2699, "XLB"), (2800, 2899, "XLB"), (3300, 3399, "XLB"),
        (1500, 1799, "XLI"), (3400, 3599, "XLI"), (3720, 3799, "XLI"), (4000, 4799, "XLI"), (5000, 5199, "XLI"), (7300, 8999, "XLI"),
        (2000, 3999, "XLI"),
    ]
    for lo, hi, fund in rules:
        if lo <= s <= hi:
            return fund
    return None


def dividend_events(chart: Dict[str, Any]) -> List[Tuple[date, float]]:
    """(payment date, cash per share) from a Yahoo chart result, oldest first."""
    events = ((chart or {}).get("events") or {}).get("dividends") or {}
    out = []
    for e in events.values():
        try:
            out.append((datetime.fromtimestamp(int(e["date"]), tz=timezone.utc).date(), float(e["amount"])))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out)


def trailing_yield(chart: Dict[str, Any], today: date) -> Optional[float]:
    """Dividends paid in the last 12 months ÷ the latest price (for SPY and sector funds)."""
    price = ((chart or {}).get("meta") or {}).get("regularMarketPrice")
    ttm = sum(a for d, a in dividend_events(chart) if (today - d).days <= 365)
    return ttm / price if price and ttm else None


def _cagr(a: Optional[float], b: Optional[float], years: int) -> Optional[float]:
    """Compound annual growth rate from a to b over `years`; None unless both are positive."""
    return (b / a) ** (1 / years) - 1 if a and b and a > 0 and b > 0 and years > 0 else None


def dividend_profile(events: List[Tuple[date, float]], price: Optional[float], today: date,
                     dividends_paid: List[Optional[float]], net_income: List[Optional[float]], fcf: List[Optional[float]],
                     buybacks: List[Optional[float]], fiscal_labels: List[str], market_cap: Optional[float],
                     market_yield: Optional[float], sector_yield: Optional[float]) -> Dict[str, Any]:
    """Dividend quality for the Dividends tab, from payment events and 10-K cash flows.

    * Yield = dividends paid in the last 12 months / price; forward yield = latest payment x
      payments a year / price.
    * Growth: 1-, 5- and 10-year CAGR of calendar-year totals (the current, incomplete year is
      excluded); the raise streak counts consecutive years with a higher total; a cut is a fall
      of more than 5% in a calendar year.
    * Payout ratio = dividends paid / net income; cash payout = dividends paid / free cash flow;
      shareholder yield = (dividends + buybacks) / market cap.
    * Five pass/fail checks (covered by earnings <= 75%, by free cash flow <= 80%, no cuts in 10
      years, 5-year growth > 0, yield at or above the S&P 500) and a run-rate projection grown at
      the 5-year rate.
    """
    ttm_events = [(d, a) for d, a in events if (today - d).days <= 365]
    ttm = sum(a for _, a in ttm_events)
    pays = bool(ttm_events)
    per_year: Dict[int, float] = {}
    for d, a in events:
        per_year[d.year] = per_year.get(d.year, 0.0) + a
    full_years = sorted(y for y in per_year if y < today.year)          # the current year is still incomplete
    history = [{"year": y, "dps": per_year[y]} for y in full_years[-10:]]

    # consecutive full years with a higher total than the year before (a cut or pause ends the streak)
    streak = 0
    for prev, cur in zip(reversed(full_years[:-1]), reversed(full_years)):
        if cur != prev + 1 or per_year[cur] <= per_year[prev] * 1.001:
            break
        streak += 1
    cuts = [cur for prev, cur in zip(full_years, full_years[1:]) if cur >= today.year - 10 and per_year[cur] < per_year[prev] * 0.95]
    last = full_years[-1] if full_years else None
    g1 = _cagr(per_year.get(last - 1), per_year.get(last), 1) if last else None
    g5 = _cagr(per_year.get(last - 5), per_year.get(last), 5) if last else None
    g10 = _cagr(per_year.get(last - 10), per_year.get(last), 10) if last else None

    latest = events[-1] if events else None
    per_year_count = len(ttm_events) or None
    run_rate = latest[1] * per_year_count if pays and latest and per_year_count else None
    yld = ttm / price if pays and price else None
    fwd = run_rate / price if run_rate and price else None

    def ratio(a, b):
        return a / b if a is not None and b not in (None, 0) and b > 0 else None
    i = len(fiscal_labels) - 1
    payout = ratio(dividends_paid[i], net_income[i]) if i >= 0 and pays else None
    cash_payout = ratio(dividends_paid[i], fcf[i]) if i >= 0 and pays else None
    shareholder_yield = ((dividends_paid[i] or 0) + (buybacks[i] or 0)) / market_cap if i >= 0 and market_cap else None

    projection = []
    if run_rate:
        growth = g5 if g5 is not None and -0.2 < g5 < 0.3 else 0.0
        projection = [{"year": today.year + k, "dps": run_rate * (1 + growth) ** k} for k in range(0, 4)]

    checks = []
    if pays:
        checks = [
            {"ok": payout is not None and payout <= 0.75, "label": "Covered by earnings",
             "detail": f"Paid out {payout:.0%} of {fiscal_labels[i]} net income" if payout is not None else "Net income or dividends paid not reported"},
            {"ok": cash_payout is not None and cash_payout <= 0.8, "label": "Covered by free cash flow",
             "detail": f"Used {cash_payout:.0%} of {fiscal_labels[i]} free cash flow" if cash_payout is not None else "Free cash flow not available"},
            {"ok": not cuts, "label": "No cuts in 10 years",
             "detail": "Never cut by more than 5% in a calendar year" if not cuts else f"Cut in {', '.join(map(str, cuts))}"},
            {"ok": g5 is not None and g5 > 0, "label": "Growing over 5 years",
             "detail": f"{g5:+.1%} a year since {last - 5}" if g5 is not None else "Less than 5 full years of payments"},
            {"ok": yld is not None and market_yield is not None and yld >= market_yield, "label": "Yield above the market",
             "detail": f"{yld:.2%} vs {market_yield:.2%} for the S&P 500" if yld is not None and market_yield is not None else "Market yield unavailable"},
        ]
    return {
        "pays_dividend": pays, "ttm_dps": ttm if pays else None, "yield": yld, "forward_yield": fwd, "run_rate_dps": run_rate,
        "frequency": per_year_count, "latest": {"date": latest[0].isoformat(), "dps": latest[1]} if latest else None,
        "last_ever": latest[0].isoformat() if latest else None,
        "growth": {"1y": g1, "5y": g5, "10y": g10}, "streak_years": streak, "streak_at_least": bool(full_years) and streak == len(full_years) - 1, "cuts": cuts,
        "payout_ratio": payout, "cash_payout_ratio": cash_payout, "shareholder_yield": shareholder_yield,
        "history": history, "projection": projection, "checks": checks,
        "coverage": [{"label": fiscal_labels[k], "dividends": dividends_paid[k], "net_income": net_income[k], "fcf": fcf[k], "buybacks": buybacks[k]} for k in range(len(fiscal_labels))],
    }
