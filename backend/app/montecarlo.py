"""Monte Carlo engines for FinAI Research Lab.

Pure numpy: no network, FastAPI or pydantic imports, so every function can be
unit-tested with synthetic inputs. main.py fetches the market data and calls in.

Two engines:

* simulate_prices: future price paths from historical returns
  (bootstrap, geometric Brownian motion or Student-t shocks).
* simulate_dcf: a DCF re-run many times with uncertain growth, terminal growth,
  beta, market return and cost of debt.

Both return summaries (percentiles, histograms, a few sample paths), never the
raw simulation arrays, to keep responses small.
"""
from __future__ import annotations

import math
import secrets
from typing import Any, Dict, Iterable, List, Optional

import numpy as np

PERCENTILES = (5, 25, 50, 75, 95)
# Upper bound on n_paths * steps. One float64 array of this size is about 40 MB,
# and the price engine holds two at its peak, which fits a 512 MB instance.
MAX_CELLS = 5_000_000
MAX_BAND_POINTS = 60
SAMPLE_PATHS = 20
HISTOGRAM_BINS = 40
MIN_RETURNS = 30
PRICE_METHODS = ("bootstrap", "gbm", "student_t")
DRIFT_MODES = ("historical", "risk_neutral", "custom")
# Same clamp the deterministic valuation applies to growth.
GROWTH_FLOOR, GROWTH_CAP = -0.20, 0.30


class MonteCarloError(ValueError):
    """Inputs the simulation cannot run with. main.py maps this to HTTP 422."""


# ---------------------------------------------------------------- helpers


def resolve_seed(seed: Optional[int]) -> int:
    """Use the caller's seed, or draw one so the run can still be reproduced."""
    return int(seed) if seed is not None else secrets.randbelow(2**31)


def log_returns(closes: Iterable[Optional[float]]) -> np.ndarray:
    """Log returns between consecutive valid closes (None, NaN and <= 0 dropped)."""
    values = np.asarray([c for c in closes if c is not None], dtype=float)
    values = values[np.isfinite(values) & (values > 0)]
    returns = np.diff(np.log(values))
    if returns.size < MIN_RETURNS:
        raise MonteCarloError(
            f"At least {MIN_RETURNS} historical returns are required; got {returns.size}."
        )
    return returns


def _percentiles(values: np.ndarray) -> Dict[str, float]:
    points = np.percentile(values, PERCENTILES)
    return {f"p{p}": float(v) for p, v in zip(PERCENTILES, points)}


def _histogram(values: np.ndarray, bins: int = HISTOGRAM_BINS) -> Dict[str, Any]:
    """Histogram over the central 99% so a few extreme draws do not flatten it.

    Draws outside that range are counted in below_range / above_range.
    """
    lo, hi = (float(x) for x in np.percentile(values, [0.5, 99.5]))
    if hi <= lo:  # every draw (nearly) identical
        pad = max(abs(lo) * 1e-6, 1e-9)
        lo, hi = lo - pad, hi + pad
    counts, edges = np.histogram(values, bins=bins, range=(lo, hi))
    return {
        "bins": [
            {"start": float(edges[i]), "end": float(edges[i + 1]), "count": int(counts[i])}
            for i in range(bins)
        ],
        "below_range": int(np.count_nonzero(values < lo)),
        "above_range": int(np.count_nonzero(values > hi)),
        "total": int(values.size),
    }


def _band_steps(steps: int) -> np.ndarray:
    """At most MAX_BAND_POINTS evenly spaced step indices, always 0 and the last."""
    count = min(steps + 1, MAX_BAND_POINTS)
    return np.unique(np.linspace(0, steps, count).round().astype(int))


def _spearman(x: np.ndarray, y: np.ndarray) -> Optional[float]:
    """Rank correlation; None when either input never varies."""
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        return None
    rx = np.argsort(np.argsort(x))
    ry = np.argsort(np.argsort(y))
    return float(np.corrcoef(rx, ry)[0, 1])


# ---------------------------------------------------------------- price paths


def simulate_prices(
    start_price: float,
    returns: np.ndarray,
    steps: int,
    n_paths: int,
    *,
    method: str = "bootstrap",
    drift: str = "historical",
    expected_return: Optional[float] = None,
    periods_per_year: int = 252,
    dof: float = 5.0,
    seed: Optional[int] = None,
) -> Dict[str, Any]:
    """Simulate price paths and summarise their distribution.

    returns: historical log returns, one per period (day or week).
    method:
        bootstrap  resample the historical returns (keeps fat tails and skew)
        gbm        normal log returns: geometric Brownian motion
        student_t  fat-tailed t shocks, rescaled to the historical volatility
    drift:
        historical    keep the mean historical log return
        risk_neutral  expected_return is the risk-free rate
        custom        expected_return is the user's annual expected return
    expected_return is an annual, continuously compounded arithmetic drift mu;
    each period's log drift is then (mu - sigma^2 / 2) * dt.
    """
    if method not in PRICE_METHODS:
        raise MonteCarloError(f"method must be one of {', '.join(PRICE_METHODS)}.")
    if drift not in DRIFT_MODES:
        raise MonteCarloError(f"drift must be one of {', '.join(DRIFT_MODES)}.")
    if start_price is None or not math.isfinite(start_price) or start_price <= 0:
        raise MonteCarloError("A positive starting price is required.")
    if steps < 1 or n_paths < 1:
        raise MonteCarloError("steps and n_paths must be at least 1.")
    if steps * n_paths > MAX_CELLS:
        raise MonteCarloError(
            f"paths x steps = {steps * n_paths:,} exceeds the limit of {MAX_CELLS:,}. "
            "Use fewer paths or a shorter horizon."
        )
    if method == "student_t" and dof <= 2:
        raise MonteCarloError("Student-t degrees of freedom must be above 2 (finite variance).")

    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if r.size < MIN_RETURNS:
        raise MonteCarloError(f"At least {MIN_RETURNS} historical returns are required; got {r.size}.")

    dt = 1.0 / periods_per_year
    hist_mu = float(r.mean())
    sigma = float(r.std(ddof=1))
    sigma_annual = sigma * math.sqrt(periods_per_year)
    if drift == "historical":
        mu_step = hist_mu
    else:
        if expected_return is None or not math.isfinite(expected_return):
            raise MonteCarloError(f"expected_return is required for drift='{drift}'.")
        mu_step = (expected_return - 0.5 * sigma_annual**2) * dt

    seed = resolve_seed(seed)
    rng = np.random.default_rng(seed)

    # Log prices are built in place inside one (n_paths, steps + 1) array.
    paths = np.empty((n_paths, steps + 1))
    paths[:, 0] = 0.0
    if method == "bootstrap":
        pool = r - hist_mu + mu_step  # re-centre on the chosen drift, keep the shape
        paths[:, 1:] = pool[rng.integers(0, pool.size, size=(n_paths, steps))]
    elif method == "gbm":
        paths[:, 1:] = rng.standard_normal((n_paths, steps))
        paths[:, 1:] *= sigma
        paths[:, 1:] += mu_step
    else:  # student_t: unit-variance t shocks
        paths[:, 1:] = rng.standard_t(dof, size=(n_paths, steps))
        paths[:, 1:] *= sigma * math.sqrt((dof - 2) / dof)
        paths[:, 1:] += mu_step
    np.cumsum(paths, axis=1, out=paths)
    np.exp(paths, out=paths)
    paths *= start_price

    terminal = paths[:, -1].copy()
    total_return = terminal / start_price - 1
    var_cut = float(np.percentile(total_return, 5))
    tail = total_return[total_return <= var_cut]

    band_idx = _band_steps(steps)
    band_values = np.percentile(paths[:, band_idx], PERCENTILES, axis=0)
    band_means = paths[:, band_idx].mean(axis=0)
    bands = []
    for col, step in enumerate(band_idx):
        row = {"step": int(step)}
        row.update({f"p{p}": float(band_values[i, col]) for i, p in enumerate(PERCENTILES)})
        row["mean"] = float(band_means[col])
        bands.append(row)
    sample_paths = paths[:SAMPLE_PATHS, band_idx].tolist()

    # Max drawdown per path: running peak, then price / peak, written into one buffer.
    peak = np.maximum.accumulate(paths, axis=1)
    np.divide(paths, peak, out=peak)
    max_drawdown = peak.min(axis=1) - 1.0
    del peak, paths

    mean_terminal = float(terminal.mean())
    std_terminal = float(terminal.std(ddof=1))
    standard_error = std_terminal / math.sqrt(n_paths)

    # Exact E[S_T] where it exists, to check the simulation converged.
    if method == "gbm":
        analytic = start_price * math.exp(steps * (mu_step + 0.5 * sigma**2))
    elif method == "bootstrap":
        analytic = start_price * float(np.mean(np.exp(pool))) ** steps
    else:
        analytic = None  # a t-distributed log return has no finite E[exp(r)]
    if analytic is not None:
        gap = abs(mean_terminal - analytic)
        z_score = (mean_terminal - analytic) / standard_error if standard_error > 0 else 0.0
        # Within 4 standard errors, or within float rounding when volatility is ~0.
        passed = gap <= max(4 * standard_error, 1e-9 * abs(analytic))
    else:
        z_score, passed = None, None

    years_of_data = r.size / periods_per_year
    return {
        "method": method,
        "drift": drift,
        "seed": seed,
        "n_paths": n_paths,
        "steps": steps,
        "periods_per_year": periods_per_year,
        "horizon_years": steps / periods_per_year,
        "start_price": float(start_price),
        "estimation": {
            "observations": int(r.size),
            "historical_log_return_annual": hist_mu * periods_per_year,
            "sigma_annual": sigma_annual,
            # How uncertain the historical drift is: sigma / sqrt(years of data).
            "drift_standard_error_annual": sigma_annual / math.sqrt(years_of_data),
            "log_drift_per_period_used": mu_step,
            "expected_return_input": expected_return,
            "student_t_dof": dof if method == "student_t" else None,
        },
        "terminal": {
            "mean": mean_terminal,
            "std": std_terminal,
            "standard_error": standard_error,
            "percentiles": _percentiles(terminal),
        },
        "risk": {
            "expected_return": mean_terminal / start_price - 1,
            "median_return": float(np.median(total_return)),
            "var_95": -var_cut,
            "cvar_95": -float(tail.mean()),
            "prob_loss": float(np.mean(total_return < 0)),
            "note": "VaR and CVaR are losses over the whole horizon, as a fraction of the start price.",
        },
        "max_drawdown": {
            "mean": float(max_drawdown.mean()),
            "percentiles": _percentiles(max_drawdown),
        },
        "bands": bands,
        "sample_paths": sample_paths,
        "histogram": _histogram(terminal),
        "numerical_verification": {
            "check": "Simulated mean terminal price vs its closed-form expectation",
            "analytic_expected_terminal": analytic,
            "simulated_mean_terminal": mean_terminal,
            "z_score": z_score,
            "verified": passed,
            "note": None
            if analytic is not None
            else "No closed form: E[exp(r)] is infinite for Student-t returns.",
        },
    }


# ---------------------------------------------------------------- DCF


def dcf_value_per_share(
    fcf0: float,
    growth: np.ndarray,
    wacc: np.ndarray,
    terminal_growth: np.ndarray,
    cash: float,
    debt: float,
    shares: float,
) -> np.ndarray:
    """Vectorised DCF value per share.

    growth: (n, years) growth for each year, or (years,) for one run.
    wacc, terminal_growth: (n,) or scalars.
    Mirrors main.valuation: FCF_t = FCF_0 * prod(1 + g), Gordon terminal value
    on the final year's FCF, then equity = EV + cash - debt.
    """
    growth = np.atleast_2d(np.asarray(growth, dtype=float))
    years = growth.shape[1]
    wacc = np.broadcast_to(np.asarray(wacc, dtype=float), (growth.shape[0],))
    tg = np.broadcast_to(np.asarray(terminal_growth, dtype=float), (growth.shape[0],))
    fcfs = fcf0 * np.cumprod(1 + growth, axis=1)
    discount = (1 + wacc)[:, None] ** np.arange(1, years + 1)
    pv_fcfs = (fcfs / discount).sum(axis=1)
    terminal_value = fcfs[:, -1] * (1 + tg) / (wacc - tg)
    enterprise_value = pv_fcfs + terminal_value / (1 + wacc) ** years
    return (enterprise_value + cash - debt) / shares


def simulate_dcf(
    *,
    fcf0: float,
    cash: float,
    debt: float,
    shares: float,
    market_cap: float,
    current_price: Optional[float],
    risk_free_rate: float,
    beta: float,
    beta_se: float,
    market_return: float,
    market_return_sd: float,
    cost_of_debt: float,
    cost_of_debt_sd: float,
    tax_rate: float,
    growth: float,
    growth_sd: float,
    growth_year_sd: float,
    terminal_growth: float,
    terminal_growth_sd: float,
    growth_terminal_corr: float,
    years: int,
    n_sims: int,
    min_wacc_spread: float = 0.01,
    seed: Optional[int] = None,
    max_batches: int = 20,
) -> Dict[str, Any]:
    """Re-run the DCF n_sims times with uncertain inputs.

    Each simulation draws:
      * a long-run growth rate g ~ N(growth, growth_sd), and terminal growth
        ~ N(terminal_growth, terminal_growth_sd), correlated by growth_terminal_corr;
      * a growth rate for each year: g + N(0, growth_year_sd), clamped to [-20%, 30%];
      * beta ~ N(beta, beta_se) and market return ~ N(market_return, market_return_sd),
        which set the cost of equity through CAPM;
      * cost of debt ~ N(cost_of_debt, cost_of_debt_sd), floored at 0.
    WACC uses the same market-value weights as the deterministic valuation.
    Draws with WACC - terminal growth < min_wacc_spread are rejected and redrawn,
    because the Gordon terminal value explodes as the two converge.
    """
    if shares in (None, 0):
        raise MonteCarloError("Shares outstanding are required.")
    if not 1 <= years <= 30:
        raise MonteCarloError("forecast_years must be between 1 and 30.")
    if not -1 <= growth_terminal_corr <= 1:
        raise MonteCarloError("growth_terminal_corr must be between -1 and 1.")
    if min(beta_se, market_return_sd, cost_of_debt_sd, growth_sd, growth_year_sd, terminal_growth_sd) < 0:
        raise MonteCarloError("Standard deviations cannot be negative.")

    total_capital = debt + market_cap
    equity_weight = market_cap / total_capital if total_capital else 1.0
    debt_weight = debt / total_capital if total_capital else 0.0
    rho = growth_terminal_corr

    seed = resolve_seed(seed)
    rng = np.random.default_rng(seed)

    def draw(size: int) -> Dict[str, np.ndarray]:
        """Draw `size` correlated input scenarios and keep the usable ones.

        Long-run growth and terminal growth share a standard normal with correlation rho; each
        forecast year adds its own noise, clipped to [GROWTH_FLOOR, GROWTH_CAP]. Beta, market return
        and cost of debt are drawn independently, and each draw's WACC is rebuilt from CAPM. Draws
        whose WACC - terminal growth spread is below min_wacc_spread are dropped (the Gordon terminal
        value would explode).
        """
        z = rng.standard_normal((size, 2))
        z_growth = z[:, 0]
        z_terminal = rho * z[:, 0] + math.sqrt(1 - rho**2) * z[:, 1]
        long_run = growth + growth_sd * z_growth
        yearly = np.clip(
            long_run[:, None] + growth_year_sd * rng.standard_normal((size, years)),
            GROWTH_FLOOR,
            GROWTH_CAP,
        )
        tg = terminal_growth + terminal_growth_sd * z_terminal
        b = beta + beta_se * rng.standard_normal(size)
        mr = market_return + market_return_sd * rng.standard_normal(size)
        kd = np.maximum(cost_of_debt + cost_of_debt_sd * rng.standard_normal(size), 0.0)
        ke = risk_free_rate + b * (mr - risk_free_rate)
        wacc = equity_weight * ke + debt_weight * kd * (1 - tax_rate)
        keep = wacc - tg >= min_wacc_spread
        return {
            "growth": yearly[keep],
            "terminal_growth": tg[keep],
            "beta": b[keep],
            "market_return": mr[keep],
            "cost_of_debt": kd[keep],
            "cost_of_equity": ke[keep],
            "wacc": wacc[keep],
        }

    batches: List[Dict[str, np.ndarray]] = []
    accepted = drawn = 0
    while accepted < n_sims and len(batches) < max_batches:
        batch = draw(n_sims)
        drawn += n_sims
        accepted += batch["wacc"].size
        batches.append(batch)
    acceptance = accepted / drawn
    if accepted < n_sims or acceptance < 0.5:
        raise MonteCarloError(
            f"Only {acceptance:.0%} of draws had WACC at least {min_wacc_spread:.1%} above "
            "terminal growth. Lower the terminal growth, narrow the spreads, or lower min_wacc_spread."
        )
    sims = {k: np.concatenate([b[k] for b in batches])[:n_sims] for k in batches[0]}

    values = dcf_value_per_share(
        fcf0, sims["growth"], sims["wacc"], sims["terminal_growth"], cash, debt, shares
    )
    mean_growth = sims["growth"].mean(axis=1)
    std = float(values.std(ddof=1))

    drivers = {
        "average_growth": _spearman(mean_growth, values),
        "terminal_growth": _spearman(sims["terminal_growth"], values),
        "wacc": _spearman(sims["wacc"], values),
        "beta": _spearman(sims["beta"], values),
        "market_return": _spearman(sims["market_return"], values),
        "cost_of_debt": _spearman(sims["cost_of_debt"], values),
    }
    return {
        "seed": seed,
        "n_sims": n_sims,
        "draws_rejected": drawn - accepted,
        "acceptance_rate": acceptance,
        "value_per_share": {
            "mean": float(values.mean()),
            "std": std,
            "standard_error": std / math.sqrt(n_sims),
            "percentiles": _percentiles(values),
            "prob_negative": float(np.mean(values < 0)),
        },
        "current_price": current_price,
        "prob_above_current_price": float(np.mean(values > current_price))
        if current_price
        else None,
        "histogram": _histogram(values),
        "input_distributions": {
            "average_growth": _percentiles(mean_growth),
            "terminal_growth": _percentiles(sims["terminal_growth"]),
            "beta": _percentiles(sims["beta"]),
            "market_return": _percentiles(sims["market_return"]),
            "cost_of_equity": _percentiles(sims["cost_of_equity"]),
            "cost_of_debt": _percentiles(sims["cost_of_debt"]),
            "wacc": _percentiles(sims["wacc"]),
        },
        "assumptions": {
            "growth_mean": growth,
            "growth_sd": growth_sd,
            "growth_year_sd": growth_year_sd,
            "terminal_growth_mean": terminal_growth,
            "terminal_growth_sd": terminal_growth_sd,
            "growth_terminal_corr": rho,
            "beta_mean": beta,
            "beta_se": beta_se,
            "market_return_mean": market_return,
            "market_return_sd": market_return_sd,
            "cost_of_debt_mean": cost_of_debt,
            "cost_of_debt_sd": cost_of_debt_sd,
            "risk_free_rate": risk_free_rate,
            "tax_rate": tax_rate,
            "equity_weight": equity_weight,
            "debt_weight": debt_weight,
            "forecast_years": years,
            "min_wacc_spread": min_wacc_spread,
        },
        # Rank correlation of each input with value per share: a tornado-style ranking.
        "driver_rank_correlations": drivers,
    }
