import pytest
from fastapi.testclient import TestClient

import app.main as main
from app import mna


def co(symbol, price, shares, ni, revenue=100e9, debt=10e9, cash=5e9, fcf=None, cap=None):
    return {"symbol": symbol, "name": symbol, "currency": "USD", "price": price, "shares": shares, "market_cap": cap or price * shares,
            "debt": debt, "cash": cash, "revenue": revenue, "net_income": ni, "fcf": fcf if fcf is not None else ni,
            "operating_margin": 0.3, "eps": ni / shares, "pe": None, "tax_rate": 0.2}


A = co("ACQ", 100.0, 1e9, 10e9)            # EPS 10, P/E 10
T = co("TGT", 50.0, 200e6, 0.5e9, revenue=8e9)  # EPS 2.5, P/E 20


def test_all_cash_deal_matches_a_hand_calculation():
    r = mna.deal_analysis(A, T, premium=0.2, stock_pct=0.0, synergies=0.0, cost_of_debt=0.05, tax_rate=0.2)
    equity = 60.0 * 200e6                      # 12B
    pf_ni = 10e9 + 0.5e9 - equity * 0.05 * 0.8  # interest after tax 0.48B
    assert r["deal"]["equity_value"] == pytest.approx(equity)
    assert r["accretion"]["pro_forma_eps"] == pytest.approx(pf_ni / 1e9)
    assert r["accretion"]["verdict"] == "accretive"
    assert r["deal"]["pe_paid"] == pytest.approx(60.0 / 2.5)


def test_buying_a_higher_pe_target_with_stock_is_dilutive_without_synergies():
    r = mna.deal_analysis(A, T, premium=0.3, stock_pct=1.0, synergies=0.0, cost_of_debt=0.05, tax_rate=0.2)
    assert r["accretion"]["accretion"] < 0 and r["accretion"]["verdict"] == "dilutive"
    assert r["deal"]["new_shares"] == pytest.approx(65.0 * 200e6 / 100.0)


def test_breakeven_synergies_make_the_deal_exactly_neutral():
    r = mna.deal_analysis(A, T, premium=0.3, stock_pct=1.0, synergies=0.0, cost_of_debt=0.05, tax_rate=0.2)
    be = r["accretion"]["breakeven_synergies"]
    assert be > 0
    at_be = mna.deal_analysis(A, T, premium=0.3, stock_pct=1.0, synergies=be, cost_of_debt=0.05, tax_rate=0.2)
    assert at_be["accretion"]["accretion"] == pytest.approx(0, abs=1e-12)
    assert r["numerical_verification"]["verified"]


def test_sensitivity_grid_and_curve_shapes():
    r = mna.deal_analysis(A, T, premium=0.3, stock_pct=0.5, synergies=1e8, cost_of_debt=0.05, tax_rate=0.2)
    assert len(r["sensitivity"]["rows"]) == 5 and len(r["sensitivity"]["rows"][0]) == 6
    acc = [p["accretion"] for p in r["synergy_curve"]]
    assert acc == sorted(acc)  # more synergies never hurt


def test_warnings_for_loss_making_target_and_large_deal():
    loss = co("LOSS", 50.0, 200e6, -1e9)
    big = co("BIG", 100.0, 900e6, 5e9)
    r = mna.deal_analysis(A, loss, premium=0.2, stock_pct=0.5, synergies=0, cost_of_debt=0.05)
    assert r["deal"]["pe_paid"] is None and any("loss-making" in w for w in r["warnings"])
    assert any("transformational" in w for w in mna.deal_analysis(A, big, premium=0.3, stock_pct=0.5, synergies=0, cost_of_debt=0.05)["warnings"])


def test_missing_data_raises():
    with pytest.raises(ValueError, match="TGT price"):
        mna.deal_analysis(A, {**T, "price": None}, premium=0.2, stock_pct=0.5, synergies=0, cost_of_debt=0.05)


def test_financial_diligence_findings():
    st = {"fiscal_years": [{"label": "FY1"}, {"label": "FY2"}, {"label": "FY3"}], "sections": [{"rows": [
        {"key": "revenue", "values": [100, 90, 80]}, {"key": "operating_income", "values": [30, 20, 10]},
        {"key": "net_income", "values": [20, 15, 10]}, {"key": "fcf", "values": [10, 5, -2]},
        {"key": "long_term_debt", "values": [10, 30, 60]}, {"key": "cash", "values": [5, 5, 5]}, {"key": "equity", "values": [50, 50, 50]}]}]}
    fd = mna.financial_diligence(st)
    text = " ".join(f["text"] for f in fd["findings"])
    assert fd["years"] == ["FY1", "FY2", "FY3"]
    for phrase in ("fell", "compressed", "negative", "Net debt rose"):
        assert phrase in text


def fake_market(sym, price, shares, ni, revenue):
    return {"symbol": sym, "quote": {"price": price}, "fundamentals": {"Name": sym, "Currency": "USD", "SharesOutstanding": shares, "MarketCapitalization": price * shares,
            "Debt": 1e9, "Cash": 2e9, "RevenueTTM": revenue, "NetIncomeTTM": ni, "FCF": ni, "EffectiveTaxRate": 0.2}}


def test_mna_endpoint(monkeypatch):
    data = {"AAA": fake_market("AAA", 100, 1e9, 10e9, 80e9), "BBB": fake_market("BBB", 40, 300e6, 0.6e9, 9e9)}
    monkeypatch.setattr(main, "get_market_data", lambda s, *a: data[s])
    monkeypatch.setattr(main, "financial_statements", lambda s, y: {})
    c = TestClient(main.app)
    r = c.post("/api/mna/analysis", json={"acquirer": "aaa", "target": "bbb", "premium": 0.25, "stock_pct": 0.5})
    assert r.status_code == 200
    d = r.json()
    assert d["synergies_defaulted"] and d["assumptions"]["synergies"] == pytest.approx(0.02 * 9e9)
    assert set(d["diligence"]) == {"AAA", "BBB"}
    assert c.post("/api/mna/analysis", json={"acquirer": "AAA", "target": "aaa"}).status_code == 422


def test_mna_memo_cites_target_filings(monkeypatch):
    monkeypatch.setattr(main, "fetch_filings", lambda s, refresh=False: {"documents": [{"form": "10-K", "filing_date": "2026-01-01"}]})
    chunk = {"document_id": "d1", "chunk_index": 1, "chunk_count": 3, "filename": "t.htm", "text": "customers and competition", "symbol": "BBB",
             "source": "SEC EDGAR", "form": "10-K", "filing_date": "2026-01-01", "url": "https://sec.gov/x.htm", "page": None}
    monkeypatch.setattr(main, "retrieve_documents", lambda q, k, symbol=None: [chunk] if symbol == "BBB" else [])
    prompts = []
    monkeypatch.setattr(main, "openrouter_chat", lambda model, messages, **k: prompts.append(messages[1]["content"]) or "## Deal summary\nOk [SOURCE 1].")
    monkeypatch.setattr(main, "OPENROUTER_API_KEY", "k")
    r = TestClient(main.app).post("/api/mna/diligence", json={"acquirer": "AAA", "target": "BBB"})
    assert r.status_code == 200
    d = r.json()
    assert len(d["sources"]) == 1 and d["sources"][0]["number"] == 1 and "workstream" in d["sources"][0]
    assert "TARGET: BBB" in prompts[0]


def test_esg_and_mna_reports_do_not_need_a_model_field():
    # The ESG tab and the M&A page post without "model"; a 422 here silently broke both downloads.
    c = TestClient(main.app)
    esg = {"analysis": "## Summary\nFine [SOURCE 1].", "sources": [{"number": 1, "title": "X 10-K", "excerpt": "e"}], "documents": []}
    r = c.post("/api/reports/equity", json={"symbol": "X", "kind": "esg", "esg": esg})
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    an = mna.deal_analysis(A, T, premium=0.3, stock_pct=0.5, synergies=1e8, cost_of_debt=0.05)
    an["diligence"], an["pro_forma"] = {}, an["pro_forma"]
    r = c.post("/api/reports/equity", json={"symbol": "ACQ", "kind": "mna", "mna": {"analysis": an}})
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    # both were saved to the library, newest first, and download byte-for-byte
    saved = c.get("/api/reports").json()["reports"]
    assert [x["kind"] for x in saved] == ["mna", "esg"] and saved[0]["report_id"] == r.headers["x-report-id"]
    assert saved[0]["title"].startswith("ACQ acquiring") and c.get(f"/api/reports/{saved[0]['report_id']}").content == r.content
