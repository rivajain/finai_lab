"""Endpoint tests. Yahoo and SEC calls are replaced with synthetic data."""
import numpy as np
import pytest
from fastapi.testclient import TestClient

import app.main as main


def fake_chart(symbol, range_="1y", interval="1d"):
    if symbol == "^TNX":
        return {"meta": {"regularMarketPrice": 4.2}}
    n = 261 if interval == "1wk" else 252
    sigma = 0.035 if interval == "1wk" else 0.015
    closes = list(100 * np.exp(np.cumsum(np.random.default_rng(0).normal(0.0005, sigma, n))))
    closes[10] = None  # Yahoo leaves gaps
    return {
        "meta": {"regularMarketPrice": closes[-1], "currency": "USD", "longName": "Test Co"},
        "timestamp": [1_700_000_000 + i * (7 if interval == "1wk" else 1) * 86400 for i in range(n)],
        "indicators": {"quote": [{"close": closes}]},
    }


def fake_market(symbol, chart_period="1y"):
    return {
        "symbol": symbol.upper(),
        "source": "Yahoo Finance Chart + SEC EDGAR",
        "retrieved_at": "2026-12-17T00:00:00+00:00",
        "quote": {"price": 100.0, "change_percent": 0.5, "volume": 1, "latest_trading_day": "2026-12-16"},
        "fundamentals": {
            "Name": "Test Co", "Currency": "USD", "MarketCapitalization": 1e11, "SharesOutstanding": 1e9,
            "PERatio": 25.0, "Debt": 2e10, "Cash": 1e10, "EPS": 4.0, "RevenueTTM": 4e10,
            "NetIncomeTTM": 4e9, "FCF": 5e9, "Beta": 1.1, "EffectiveTaxRate": 0.2,
        },
        "history": [],
        "financial_history": [],
        "data_quality": {"beta": {"value": 1.1, "std_error": 0.08, "observations": 250, "message": "ok"}},
    }


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main, "yahoo_chart", fake_chart)
    monkeypatch.setattr(main, "get_market_data", fake_market)
    return TestClient(main.app)


def test_deterministic_valuation_still_works(client):
    res = client.post("/api/valuation/workstation", json={"symbol": "test"})
    assert res.status_code == 200
    body = res.json()
    assert body["assumptions"]["risk_free_rate"] == pytest.approx(0.042)
    assert body["numerical_verification"]["verified"] is True


def test_dcf_monte_carlo_endpoint(client):
    res = client.post("/api/valuation/montecarlo", json={"symbol": "test", "n_sims": 2000, "seed": 1})
    assert res.status_code == 200
    body = res.json()
    deterministic = client.post("/api/valuation/workstation", json={"symbol": "test"}).json()
    assert body["deterministic"]["dcf_value_per_share"] == pytest.approx(deterministic["dcf_value_per_share"])
    assert body["numerical_verification"]["verified"] is True
    assert body["assumptions"]["beta_se"] == 0.08
    assert body["assumptions"]["beta_se_source"] == "regression"
    assert body["n_sims"] == 2000 and body["seed"] == 1
    assert len(body["histogram"]["bins"]) == 40
    # Same seed, same answer.
    again = client.post("/api/valuation/montecarlo", json={"symbol": "test", "n_sims": 2000, "seed": 1}).json()
    assert again["value_per_share"] == body["value_per_share"]


def test_dcf_monte_carlo_scenario_shifts_the_centre(client):
    bear = client.post("/api/valuation/montecarlo", json={"symbol": "t", "scenario": "bear", "seed": 1}).json()
    bull = client.post("/api/valuation/montecarlo", json={"symbol": "t", "scenario": "bull", "seed": 1}).json()
    assert bear["assumptions"]["growth_mean"] == pytest.approx(0.035)
    assert bull["value_per_share"]["percentiles"]["p50"] > bear["value_per_share"]["percentiles"]["p50"]


def test_dcf_monte_carlo_bad_years_is_422(client):
    res = client.post("/api/valuation/montecarlo", json={"symbol": "t", "forecast_years": 0})
    assert res.status_code == 422
    assert "forecast_years" in res.json()["detail"]


def test_price_monte_carlo_daily(client):
    res = client.post("/api/quant/montecarlo", json={"symbol": "test", "n_paths": 2000, "seed": 3})
    assert res.status_code == 200
    body = res.json()
    assert body["steps"] == 252 and body["periods_per_year"] == 252
    assert body["estimation"]["observations"] == 250  # 251 valid closes after the gap
    assert body["numerical_verification"]["verified"] is True
    assert body["bands"][0]["p50"] == pytest.approx(body["start_price"])


def test_price_monte_carlo_weekly_converts_horizon(client):
    res = client.post("/api/quant/montecarlo", json={"symbol": "t", "lookback": "5y", "horizon_days": 252, "n_paths": 1000})
    body = res.json()
    assert body["steps"] == 50 and body["periods_per_year"] == 52
    assert body["horizon_years"] == pytest.approx(50 / 52)


def test_price_monte_carlo_risk_neutral_uses_treasury_yield(client):
    body = client.post("/api/quant/montecarlo", json={"symbol": "t", "drift": "risk_neutral", "method": "gbm", "n_paths": 500}).json()
    assert body["estimation"]["expected_return_input"] == pytest.approx(0.042)


@pytest.mark.parametrize("lookback, periods", [("1y", 252), ("5y", 52)])
def test_historical_endpoint(client, lookback, periods):
    res = client.post("/api/quant/historical", json={"symbol": "t", "lookback": lookback})
    assert res.status_code == 200
    body = res.json()
    assert body["periods_per_year"] == periods
    assert body["risk_free_rate"] == pytest.approx(0.042)
    assert body["series"][0]["growth_of_100"] == pytest.approx(100)
    assert body["max_drawdown"]["value"] <= 0
    assert body["name"] == "Test Co"


@pytest.mark.parametrize(
    "payload",
    [
        {"symbol": "t", "n_paths": 100000},  # above the request limit
        {"symbol": "t", "method": "magic"},
        {"symbol": "t", "dof": 2},
        {"symbol": "t", "drift": "custom"},  # needs expected_return
        {"symbol": "t", "n_paths": 50000, "horizon_days": 1260},  # over the cell budget
    ],
)
def test_price_monte_carlo_rejects_bad_requests(client, payload):
    res = client.post("/api/quant/montecarlo", json=payload)
    assert res.status_code == 422


def test_report_includes_monte_carlo_section(client):
    mc = client.post("/api/valuation/montecarlo", json={"symbol": "t", "n_sims": 1000, "seed": 1}).json()
    res = client.post("/api/reports/equity", json={"symbol": "t", "model": "m", "monte_carlo": mc})
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert res.content.startswith(b"%PDF")


def test_report_section_handles_both_result_types():
    styles = main.getSampleStyleSheet()
    assert main.monte_carlo_report_section({}, styles) == []
    price = {"terminal": {"percentiles": {"p5": 1, "p50": 2, "p95": 3}}, "risk": {"var_95": 0.2}}
    assert len(main.monte_carlo_report_section(price, styles)) == 5
