"""Realised-performance statistics, checked on series with known answers."""
import math

import numpy as np
import pytest

from app.quant import SECONDS_PER_YEAR, QuantDataError, historical_performance

DAY = 86400


def daily_stamps(n):
    return [1_700_000_000 + i * DAY for i in range(n)]


def test_constant_growth_has_exact_return_and_zero_drawdown():
    # Price grows 10% over exactly one calendar year of evenly spaced closes.
    n = 253
    span = SECONDS_PER_YEAR
    stamps = [1_700_000_000 + span * i / (n - 1) for i in range(n)]
    closes = [100 * 1.1 ** (i / (n - 1)) for i in range(n)]
    out = historical_performance(stamps, closes, 252, 0.04)
    assert out["total_return"] == pytest.approx(0.10)
    assert out["annual_return"] == pytest.approx(0.10, rel=1e-9)
    assert out["max_drawdown"]["value"] == 0
    assert out["max_drawdown"]["recovery_timestamp"] is None
    assert out["share_of_up_periods"] == 1


def test_drawdown_peak_trough_and_recovery():
    closes = [100, 120, 90, 60, 80, 125, 110]
    stamps = daily_stamps(len(closes))
    out = historical_performance(stamps, closes, 252, 0.0)
    dd = out["max_drawdown"]
    assert dd["value"] == pytest.approx(60 / 120 - 1)
    assert dd["peak_timestamp"] == stamps[1]
    assert dd["trough_timestamp"] == stamps[3]
    assert dd["recovery_timestamp"] == stamps[5]  # first close back at or above 120
    assert out["series"][3]["drawdown"] == pytest.approx(-0.5)
    assert out["series"][-1]["growth_of_100"] == pytest.approx(110)


def test_unrecovered_drawdown_has_no_recovery_date():
    out = historical_performance(daily_stamps(4), [100, 120, 80, 100], 252, 0.0)
    assert out["max_drawdown"]["recovery_timestamp"] is None


def test_volatility_and_sharpe_formulas():
    rng = np.random.default_rng(0)
    closes = list(100 * np.cumprod(1 + rng.normal(0.0005, 0.01, 300)))
    out = historical_performance(daily_stamps(300), closes, 252, 0.03)
    r = np.diff(closes) / np.array(closes[:-1])
    vol = r.std(ddof=1) * math.sqrt(252)
    assert out["volatility"] == pytest.approx(vol)
    assert out["sharpe_ratio"] == pytest.approx((r.mean() * 252 - 0.03) / vol)
    assert out["observations"] == 299


def test_gaps_and_bad_closes_are_skipped():
    closes = [100, None, 101, float("nan"), 0, -5, 102]
    out = historical_performance(daily_stamps(len(closes)), closes, 252, 0.0)
    assert [p["close"] for p in out["series"]] == [100, 101, 102]


def test_too_little_history_is_rejected():
    with pytest.raises(QuantDataError):
        historical_performance(daily_stamps(2), [100, 101], 252, 0.0)


def test_very_short_span_does_not_annualise_to_infinity():
    out = historical_performance([0, 60, 120], [100, 150, 200], 252, 0.0)
    assert out["annual_return"] is None
    assert out["total_return"] == pytest.approx(1.0)
