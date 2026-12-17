"""Unit tests for the pure-numpy Monte Carlo engines (no network)."""
import math

import numpy as np
import pytest

from app.montecarlo import (
    MAX_BAND_POINTS,
    MAX_CELLS,
    MonteCarloError,
    SAMPLE_PATHS,
    dcf_value_per_share,
    log_returns,
    simulate_dcf,
    simulate_prices,
)


def synthetic_returns(n=252, mu=0.0004, sigma=0.015, seed=7):
    return np.random.default_rng(seed).normal(mu, sigma, n)


# ---------------------------------------------------------------- log_returns


def test_log_returns_drops_missing_and_non_positive_closes():
    closes = [100, None, 101, float("nan"), 0, 102] + [102 + i for i in range(1, 40)]
    r = log_returns(closes)
    valid = [c for c in closes if c is not None and np.isfinite(c) and c > 0]
    assert r.size == len(valid) - 1
    assert r[0] == pytest.approx(math.log(101 / 100))


def test_log_returns_requires_enough_history():
    with pytest.raises(MonteCarloError):
        log_returns([100 + i for i in range(20)])


# ---------------------------------------------------------------- price paths


@pytest.mark.parametrize("method", ["bootstrap", "gbm", "student_t"])
def test_price_simulation_is_reproducible_with_a_seed(method):
    r = synthetic_returns()
    a = simulate_prices(100, r, 63, 2000, method=method, seed=42)
    b = simulate_prices(100, r, 63, 2000, method=method, seed=42)
    c = simulate_prices(100, r, 63, 2000, method=method, seed=43)
    assert a["bands"] == b["bands"] and a["seed"] == 42
    assert a["terminal"]["mean"] != c["terminal"]["mean"]


def test_seed_is_generated_and_reported_when_missing():
    out = simulate_prices(100, synthetic_returns(), 10, 200)
    assert isinstance(out["seed"], int)
    again = simulate_prices(100, synthetic_returns(), 10, 200, seed=out["seed"])
    assert again["terminal"] == out["terminal"]


@pytest.mark.parametrize("method", ["gbm", "bootstrap"])
def test_simulated_mean_matches_closed_form(method):
    out = simulate_prices(100, synthetic_returns(), 252, 15000, method=method, seed=1)
    check = out["numerical_verification"]
    assert check["verified"] is True
    assert abs(check["z_score"]) < 4


def test_closed_form_check_passes_across_many_seeds():
    # Guard against the check being flaky: a 4-sigma test should essentially never fail.
    r = synthetic_returns(sigma=0.025)
    for seed in range(30):
        out = simulate_prices(100, r, 126, 4000, method="gbm", seed=seed)
        assert out["numerical_verification"]["verified"] is True, seed


def test_gbm_custom_drift_closed_form_is_exp_mu_t():
    out = simulate_prices(
        100, synthetic_returns(), 252, 5000, method="gbm", drift="custom", expected_return=0.08, seed=3
    )
    # E[S_T] = S_0 * exp(mu * T) for GBM with arithmetic drift mu.
    expected = 100 * math.exp(0.08)
    assert out["numerical_verification"]["analytic_expected_terminal"] == pytest.approx(expected, rel=1e-6)


def test_bootstrap_recentres_on_custom_drift_but_keeps_volatility():
    r = synthetic_returns(mu=0.002)  # strong historical drift
    out = simulate_prices(100, r, 252, 10000, method="bootstrap", drift="custom", expected_return=0.0, seed=5)
    sigma2 = out["estimation"]["sigma_annual"] ** 2
    # Median log return = drift per period * steps = -sigma^2 / 2 over one year.
    median_log = math.log(out["terminal"]["percentiles"]["p50"] / 100)
    assert median_log == pytest.approx(-0.5 * sigma2, abs=0.02)


def test_zero_volatility_gives_one_deterministic_path():
    r = np.full(100, 0.001)
    for method in ("gbm", "bootstrap"):
        out = simulate_prices(100, r, 100, 500, method=method, seed=0)
        p = out["terminal"]["percentiles"]
        assert p["p5"] == pytest.approx(100 * math.exp(0.1))
        assert p["p95"] == pytest.approx(p["p5"])
        assert out["numerical_verification"]["verified"] is True


def test_student_t_has_no_closed_form_check():
    out = simulate_prices(100, synthetic_returns(), 20, 500, method="student_t", dof=4, seed=0)
    assert out["numerical_verification"]["verified"] is None
    assert out["estimation"]["student_t_dof"] == 4


def test_risk_and_drawdown_outputs_are_consistent():
    out = simulate_prices(100, synthetic_returns(sigma=0.03), 252, 5000, seed=9)
    risk = out["risk"]
    assert risk["cvar_95"] >= risk["var_95"]
    assert 0 <= risk["prob_loss"] <= 1
    dd = out["max_drawdown"]
    assert dd["percentiles"]["p95"] <= 0 and dd["mean"] <= 0
    assert dd["percentiles"]["p5"] <= dd["percentiles"]["p50"]
    p = out["terminal"]["percentiles"]
    assert p["p5"] <= p["p25"] <= p["p50"] <= p["p75"] <= p["p95"]


def test_bands_histogram_and_sample_paths_shape():
    out = simulate_prices(100, synthetic_returns(), 252, 1000, seed=2)
    bands = out["bands"]
    assert bands[0]["step"] == 0 and bands[-1]["step"] == 252
    assert len(bands) <= MAX_BAND_POINTS
    assert all(bands[0][f"p{p}"] == pytest.approx(100) for p in (5, 25, 50, 75, 95))
    assert bands[-1]["p50"] == pytest.approx(out["terminal"]["percentiles"]["p50"])
    assert len(out["sample_paths"]) == SAMPLE_PATHS
    assert all(len(path) == len(bands) for path in out["sample_paths"])
    hist = out["histogram"]
    in_range = sum(b["count"] for b in hist["bins"])
    assert in_range + hist["below_range"] + hist["above_range"] == hist["total"] == 1000


def test_short_horizon_keeps_every_step():
    out = simulate_prices(100, synthetic_returns(), 5, 100, seed=0)
    assert [b["step"] for b in out["bands"]] == [0, 1, 2, 3, 4, 5]


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"steps": 1000, "n_paths": MAX_CELLS // 1000 + 1}, "exceeds the limit"),
        ({"method": "student_t", "dof": 2}, "degrees of freedom"),
        ({"drift": "custom"}, "expected_return is required"),
        ({"method": "magic"}, "method must be"),
        ({"start_price": 0}, "positive starting price"),
    ],
)
def test_price_simulation_rejects_bad_inputs(kwargs, message):
    args = {"start_price": 100, "returns": synthetic_returns(), "steps": 10, "n_paths": 10}
    args.update(kwargs)
    with pytest.raises(MonteCarloError, match=message):
        simulate_prices(**args)


# ---------------------------------------------------------------- DCF


DCF_BASE = dict(
    fcf0=5e9,
    cash=1e10,
    debt=2e10,
    shares=1e9,
    market_cap=1e11,
    current_price=100.0,
    risk_free_rate=0.042,
    beta=1.1,
    beta_se=0.08,
    market_return=0.10,
    market_return_sd=0.015,
    cost_of_debt=0.045,
    cost_of_debt_sd=0.005,
    tax_rate=0.2,
    growth=0.06,
    growth_sd=0.03,
    growth_year_sd=0.02,
    terminal_growth=0.025,
    terminal_growth_sd=0.005,
    growth_terminal_corr=0.5,
    years=5,
    n_sims=5000,
)


def scalar_dcf(fcf0, g, wacc, tg, years, cash, debt, shares):
    """The formula main.valuation uses, written out as a plain loop."""
    fcfs = [fcf0 * (1 + g) ** i for i in range(1, years + 1)]
    pv = sum(v / (1 + wacc) ** i for i, v in enumerate(fcfs, 1))
    terminal = fcfs[-1] * (1 + tg) / (wacc - tg)
    return (pv + terminal / (1 + wacc) ** years + cash - debt) / shares


def central_wacc(p):
    ke = p["risk_free_rate"] + p["beta"] * (p["market_return"] - p["risk_free_rate"])
    total = p["debt"] + p["market_cap"]
    return p["market_cap"] / total * ke + p["debt"] / total * p["cost_of_debt"] * (1 - p["tax_rate"])


def test_vectorised_dcf_matches_scalar_formula():
    wacc = np.array([0.08, 0.09, 0.10])
    tg = np.array([0.02, 0.025, 0.03])
    growth = np.full((3, 5), 0.06)
    got = dcf_value_per_share(5e9, growth, wacc, tg, 1e10, 2e10, 1e9)
    for k in range(3):
        assert got[k] == pytest.approx(scalar_dcf(5e9, 0.06, wacc[k], tg[k], 5, 1e10, 2e10, 1e9), rel=1e-12)


def test_dcf_with_zero_spreads_reproduces_the_deterministic_value():
    params = dict(DCF_BASE, beta_se=0, market_return_sd=0, cost_of_debt_sd=0,
                  growth_sd=0, growth_year_sd=0, terminal_growth_sd=0, n_sims=1000, seed=1)
    out = simulate_dcf(**params)
    expected = scalar_dcf(5e9, 0.06, central_wacc(params), 0.025, 5, 1e10, 2e10, 1e9)
    p = out["value_per_share"]["percentiles"]
    assert p["p5"] == pytest.approx(expected, rel=1e-12)
    assert p["p95"] == pytest.approx(expected, rel=1e-12)
    assert out["value_per_share"]["std"] == pytest.approx(0, abs=1e-9)
    assert out["prob_above_current_price"] in (0.0, 1.0)
    assert out["draws_rejected"] == 0


def test_dcf_is_reproducible_and_reports_sensible_drivers():
    a = simulate_dcf(**DCF_BASE, seed=11)
    b = simulate_dcf(**DCF_BASE, seed=11)
    assert a["value_per_share"] == b["value_per_share"]
    drivers = a["driver_rank_correlations"]
    assert drivers["average_growth"] > 0
    assert drivers["terminal_growth"] > 0
    assert drivers["wacc"] < -0.5  # discount rate dominates a long-duration DCF
    assert 0 <= a["prob_above_current_price"] <= 1
    p = a["value_per_share"]["percentiles"]
    assert p["p5"] < p["p50"] < p["p95"]


def test_dcf_constant_inputs_have_no_driver_correlation():
    out = simulate_dcf(**dict(DCF_BASE, cost_of_debt_sd=0), seed=4)
    assert out["driver_rank_correlations"]["cost_of_debt"] is None


def test_dcf_growth_terminal_correlation_is_applied():
    # Both inputs raise value, so moving together widens the distribution
    # and moving opposite narrows it.
    base = dict(DCF_BASE, beta_se=0, market_return_sd=0, cost_of_debt_sd=0, growth_year_sd=0, seed=6)
    together = simulate_dcf(**dict(base, growth_terminal_corr=0.9))
    opposite = simulate_dcf(**dict(base, growth_terminal_corr=-0.9))
    assert together["value_per_share"]["std"] > 1.5 * opposite["value_per_share"]["std"]
    tg = together["input_distributions"]["terminal_growth"]
    assert tg["p5"] < 0.025 < tg["p95"]


def test_dcf_rejects_draws_where_wacc_is_close_to_terminal_growth():
    wacc = central_wacc(DCF_BASE)
    # Terminal growth right at WACC: about half the draws fail the spread test.
    with pytest.raises(MonteCarloError, match="WACC at least"):
        simulate_dcf(**dict(DCF_BASE, terminal_growth=wacc - 0.005, seed=0))


def test_dcf_reports_rejected_draws():
    out = simulate_dcf(**dict(DCF_BASE, terminal_growth=0.045, terminal_growth_sd=0.015, seed=2))
    assert out["n_sims"] == 5000
    assert out["draws_rejected"] > 0
    assert 0.5 <= out["acceptance_rate"] < 1


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"years": 0}, "forecast_years"),
        ({"shares": 0}, "Shares outstanding"),
        ({"growth_sd": -0.1}, "cannot be negative"),
        ({"growth_terminal_corr": 1.5}, "between -1 and 1"),
    ],
)
def test_dcf_rejects_bad_inputs(kwargs, message):
    with pytest.raises(MonteCarloError, match=message):
        simulate_dcf(**dict(DCF_BASE, **kwargs))
