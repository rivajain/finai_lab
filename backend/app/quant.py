"""Realised (historical) performance of a price series. Pure numpy, no network.

Used by POST /api/quant/historical to fill the Quant page's return, Sharpe,
volatility and drawdown figures and its cumulative-performance chart.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, Optional

import numpy as np

SECONDS_PER_YEAR = 365.25 * 86400


class QuantDataError(ValueError):
    """Price history the statistics cannot be computed from. main.py maps this to HTTP 422."""


def historical_performance(
    timestamps: Iterable[int],
    closes: Iterable[Optional[float]],
    periods_per_year: int,
    risk_free_rate: float,
) -> Dict[str, Any]:
    """Buy-and-hold statistics for one price series.

    * annual_return: compound annual growth rate over the actual calendar span.
    * volatility: sample standard deviation of period returns x sqrt(periods per year).
    * sharpe_ratio: (mean period return x periods per year - risk-free rate) / volatility.
    * max_drawdown: largest fall from a running peak, with the peak, trough and
      recovery dates (recovery is None if the price has not regained the peak).
    """
    points = [
        (int(t), float(c))
        for t, c in zip(timestamps, closes)
        if c is not None and math.isfinite(c) and c > 0
    ]
    if len(points) < 3:
        raise QuantDataError("At least 3 valid closing prices are required.")
    times = np.array([p[0] for p in points], dtype=float)
    prices = np.array([p[1] for p in points])

    returns = prices[1:] / prices[:-1] - 1
    years = (times[-1] - times[0]) / SECONDS_PER_YEAR
    total_return = prices[-1] / prices[0] - 1
    try:
        annual_return = (1 + total_return) ** (1 / years) - 1 if years > 0 else None
    except OverflowError:  # a span of minutes annualises to an absurd number
        annual_return = None
    if annual_return is not None and not math.isfinite(annual_return):
        annual_return = None
    volatility = float(returns.std(ddof=1) * math.sqrt(periods_per_year))
    arithmetic_annual = float(returns.mean() * periods_per_year)
    sharpe = (arithmetic_annual - risk_free_rate) / volatility if volatility > 0 else None

    peaks = np.maximum.accumulate(prices)
    drawdowns = prices / peaks - 1
    trough = int(np.argmin(drawdowns))
    peak = int(np.argmax(prices[: trough + 1]))
    recovered = np.nonzero(prices[trough:] >= prices[peak])[0]
    recovery = trough + int(recovered[0]) if drawdowns[trough] < 0 and recovered.size else None

    def stamp(i: Optional[int]) -> Optional[int]:
        return int(times[i]) if i is not None else None

    return {
        "observations": int(returns.size),
        "periods_per_year": periods_per_year,
        "start": {"timestamp": stamp(0), "price": float(prices[0])},
        "end": {"timestamp": stamp(len(prices) - 1), "price": float(prices[-1])},
        "years": years,
        "total_return": float(total_return),
        "annual_return": float(annual_return) if annual_return is not None else None,
        "volatility": volatility,
        "risk_free_rate": risk_free_rate,
        "sharpe_ratio": float(sharpe) if sharpe is not None else None,
        "max_drawdown": {
            "value": float(drawdowns[trough]),
            "peak_timestamp": stamp(peak),
            "trough_timestamp": stamp(trough),
            "recovery_timestamp": stamp(recovery),
        },
        "share_of_up_periods": float(np.mean(returns > 0)),
        "best_period_return": float(returns.max()),
        "worst_period_return": float(returns.min()),
        "series": [
            {
                "timestamp": stamp(i),
                "close": float(prices[i]),
                "growth_of_100": float(100 * prices[i] / prices[0]),
                "drawdown": float(drawdowns[i]),
            }
            for i in range(len(prices))
        ],
        "method": (
            "Buy-and-hold on split-adjusted closes (dividends excluded). Annual return is the "
            "compound growth rate; Sharpe uses the arithmetic mean return annualised, less the risk-free rate."
        ),
    }
