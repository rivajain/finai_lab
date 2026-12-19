"""Automatic SEC filings, company-scoped retrieval, financial statements and ESG. No network."""
import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.filings import earnings_exhibit, filing_url, html_to_text, select_filings


# ---------------------------------------------------------------- filings.py


def submissions(*rows):
    keys = ("form", "accessionNumber", "filingDate", "reportDate", "primaryDocument", "items")
    return {"filings": {"recent": {k: [r[i] for r in rows] for i, k in enumerate(keys)}}}


def test_select_filings_takes_newest_of_each_and_drops_stale_10q():
    subs = submissions(
        ("8-K", "a1", "2026-11-09", "", "x.htm", "8.01,9.01"),
        ("10-K", "a2", "2026-11-03", "2026-09-26", "k.htm", ""),
        ("8-K", "a3", "2026-11-02", "", "e.htm", "2.02,9.01"),
        ("10-Q", "a4", "2026-07-31", "2026-06-27", "q.htm", ""),
        ("DEF 14A", "a5", "2026-01-08", "", "p.htm", ""),
        ("10-K", "a6", "2025-10-31", "2025-09-27", "old.htm", ""),
    )
    chosen = select_filings(subs)
    assert [(f["form"], f["accession"]) for f in chosen] == [("10-K", "a2"), ("8-K", "a3"), ("DEF 14A", "a5")]
    assert chosen[1]["label"] == "Earnings release (8-K)"


def test_select_filings_keeps_10q_newer_than_annual_and_accepts_20f():
    subs = submissions(
        ("10-Q", "q", "2026-05-01", "", "q.htm", ""),
        ("20-F", "f", "2026-03-01", "", "f.htm", ""),
    )
    assert [f["form"] for f in select_filings(subs)] == ["20-F", "10-Q"]


def test_earnings_exhibit_and_url():
    index = {"directory": {"item": [{"name": "0001-index.html"}, {"name": "a8-kex991q4.htm"}, {"name": "aapl.htm"}]}}
    assert earnings_exhibit(index) == "a8-kex991q4.htm"
    assert earnings_exhibit({"directory": {"item": [{"name": "x.htm"}]}}) is None
    assert filing_url("0000320193", "0000320193-26-000024", "a.htm") == "https://www.sec.gov/Archives/edgar/data/320193/000032019326000024/a.htm"


def test_html_to_text_drops_hidden_xbrl_and_scripts():
    html = """<html><head><title>T</title><style>p{}</style></head><body>
      <div style="display:none"><ix:header><ix:hidden>HIDDEN FACT</ix:hidden></ix:header></div>
      <p>Item 1A.&nbsp;Risk Factors</p><script>var x=1;</script>
      <table><tr><td>Revenue</td><td>$ 391,035</td></tr></table></body></html>"""
    text = html_to_text(html)
    assert "HIDDEN FACT" not in text and "var x" not in text and "T\n" not in text
    assert "Item 1A. Risk Factors" in text
    assert "Revenue | $ 391,035" in text


# ---------------------------------------------------------------- retrieval scoped by company


@pytest.fixture
def clean_store(monkeypatch):
    monkeypatch.setattr(main, "DOCS", [])
    monkeypatch.setattr(main, "DOC_META", {})
    monkeypatch.setattr(main, "FILINGS", main.OrderedDict())
    return main


def test_retrieval_only_mixes_in_the_requested_company(clean_store):
    m = clean_store
    m.index_document("AAA 10-K", [(None, "climate risk emissions targets for AAA")], symbol="AAA", source="SEC EDGAR")
    m.index_document("BBB 10-K", [(None, "climate risk emissions targets for BBB")], symbol="BBB", source="SEC EDGAR")
    m.index_document("my notes.txt", [(None, "climate notes uploaded by the user")], source="Upload")
    names = {s["filename"] for s in m.retrieve_documents("climate emissions", 10, symbol="aaa")}
    assert names == {"AAA 10-K", "my notes.txt"}
    hit = m.retrieve_documents("climate", 1, symbol="AAA")[0]
    assert not any(k.startswith("_") for k in hit)  # cached term counts never leave the server


class FakeSec:
    def __init__(self):
        self.calls = 0

    def submissions(self, cik):
        self.calls += 1
        return submissions(
            ("10-K", "k1", "2026-11-03", "2026-09-26", "k.htm", ""),
            ("DEF 14A", "p1", "2026-01-08", "", "p.htm", ""),
        )

    def filing_text(self, cik, filing):
        if filing["form"] == "DEF 14A":
            raise main.requests.ConnectionError("boom")
        return {"url": f"https://sec.example/{filing['primary_document']}", "document": filing["primary_document"],
                "text": "Board of directors oversees climate risk. " * 200, "truncated": False}


def test_fetch_filings_indexes_caches_and_reports_errors(clean_store, monkeypatch):
    m = clean_store
    sec = FakeSec()
    monkeypatch.setattr(m, "SEC_CLIENT", sec)
    monkeypatch.setattr(m, "sec_ticker_map", lambda: {"AAA": "0000000001"})
    first = m.fetch_filings("aaa")
    assert [d["form"] for d in first["documents"]] == ["10-K"]
    assert first["errors"] and "Proxy statement" in first["errors"][0]
    assert first["documents"][0]["chunks"] > 1
    assert m.fetch_filings("AAA") is first and sec.calls == 1  # cached
    chunks_before = len(m.DOCS)
    m.fetch_filings("AAA", refresh=True)
    assert sec.calls == 2 and len(m.DOCS) == chunks_before  # old copy replaced, not duplicated
    none = m.fetch_filings("ZZZ")
    assert none["documents"] == [] and "No SEC filer" in none["message"]


def test_least_recently_used_company_is_evicted(clean_store, monkeypatch):
    m = clean_store
    monkeypatch.setattr(m, "SEC_CLIENT", FakeSec())
    monkeypatch.setattr(m, "sec_ticker_map", lambda: {f"S{i}": str(i) for i in range(10)})
    monkeypatch.setattr(m, "MAX_FILING_SYMBOLS", 2)
    for s in ("S1", "S2", "S3"):
        m.fetch_filings(s)
    assert list(m.FILINGS) == ["S2", "S3"]
    assert {d["symbol"] for d in m.DOCS} == {"S2", "S3"}


# ---------------------------------------------------------------- financial statements


def fact(val, end, start=None, form="10-K", filed="2026-11-01"):
    return {"val": val, "end": end, **({"start": start} if start else {}), "form": form, "filed": filed, "fp": "FY"}


FACTS = {"entityName": "Test Co", "facts": {"us-gaap": {
    "Revenues": {"units": {"USD": [
        fact(100, "2024-12-31", "2024-01-01"), fact(120, "2025-12-31", "2025-01-01"),
        fact(30, "2025-12-31", "2025-10-01"),  # a quarter: ignored
        fact(125, "2025-12-31", "2025-01-01", filed="2027-02-01"),  # later restatement wins
    ]}},
    "NetIncomeLoss": {"units": {"USD": [fact(10, "2024-12-31", "2024-01-01"), fact(15, "2025-12-31", "2025-01-01")]}},
    "StockholdersEquity": {"units": {"USD": [fact(50, "2024-12-31"), fact(60, "2026-01-02")]}},  # 2 days off year end
    "EarningsPerShareDiluted": {"units": {"USD/shares": [fact(1.5, "2025-12-31", "2025-01-01")]}},
}}}


def test_financial_statements(monkeypatch):
    monkeypatch.setattr(main, "sec_companyfacts", lambda s: FACTS)
    out = main.financial_statements("tst")
    assert [y["label"] for y in out["fiscal_years"]] == ["FY2024", "FY2025"]
    rows = {r["key"]: r for s in out["sections"] for r in s["rows"]}
    assert rows["revenue"]["values"] == [100, 125]
    assert rows["equity"]["values"] == [50, 60]
    assert rows["eps_diluted"]["values"] == [None, 1.5]
    assert rows["revenue_growth"]["values"][1] == pytest.approx(0.25)
    assert rows["net_margin"]["values"] == [pytest.approx(0.1), pytest.approx(0.12)]
    assert rows["roe"]["values"][1] == pytest.approx(15 / 60)
    assert rows["gross_margin"]["values"] == [None, None]  # not reported, not invented


def _flow_facts(op_2025):
    y = lambda v24, v25: {"units": {"USD": [fact(v24, "2024-12-31", "2024-01-01"), fact(v25, "2025-12-31", "2025-01-01")]}}
    return {"entityName": "Flow Co", "facts": {"us-gaap": {
        "Revenues": y(100, 200), "CostOfRevenue": y(40, 80),            # gross profit derived: 60, 120
        "OperatingIncomeLoss": y(30, op_2025), "NetIncomeLoss": y(25, 70 if op_2025 > 0 else -5),
        "ResearchAndDevelopmentExpense": y(10, 20), "SellingAndMarketingExpense": y(8, 15), "GeneralAndAdministrativeExpense": y(5, 6),
        "IncomeTaxExpenseBenefit": y(6, 12),
    }}}


def test_income_flow_adds_up(monkeypatch):
    monkeypatch.setattr(main, "sec_companyfacts", lambda s: _flow_facts(60))
    fy24, fy25 = main.financial_statements("flo")["income_flow"]
    assert fy25["usable"] and fy25["gross_profit"] == 120 and fy25["operating_expenses"] == 60
    parts = {p["key"]: p["value"] for p in fy25["opex_parts"]}
    assert parts == {"rd": 20, "sm": 15, "ga": 6, "other_opex": 19}       # remainder so the opex parts sum to the total
    assert fy25["other_non_operating"] == pytest.approx(60 - 12 - 70)        # -22: income earned below operating profit
    assert fy24["other_non_operating"] == pytest.approx(30 - 6 - 25)         # -1
    for y in (fy24, fy25):   # every column of the chart sums back to revenue
        assert y["cost_of_revenue"] + y["gross_profit"] == y["revenue"]
        assert sum(p["value"] for p in y["opex_parts"]) == pytest.approx(y["operating_expenses"])
        assert y["net_income"] + y["tax"] + y["other_non_operating"] == pytest.approx(y["operating_income"])


def test_income_flow_refuses_loss_years(monkeypatch):
    monkeypatch.setattr(main, "sec_companyfacts", lambda s: _flow_facts(-10))
    fy24, fy25 = main.financial_statements("flo")["income_flow"]
    assert fy24["usable"] and not fy25["usable"] and "loss" in fy25["reason"]
    monkeypatch.setattr(main, "sec_companyfacts", lambda s: FACTS)   # no gross profit / operating income lines (like a bank)
    assert not any(y["usable"] for y in main.financial_statements("tst")["income_flow"])


def test_financials_endpoint_404_without_sec_data(monkeypatch):
    monkeypatch.setattr(main, "sec_companyfacts", lambda s: {})
    res = TestClient(main.app).get("/api/financials/XXX")
    assert res.status_code == 404


# ---------------------------------------------------------------- ESG and document endpoints


def test_esg_endpoint_grounds_prompt_in_filings(clean_store, monkeypatch):
    m = clean_store
    monkeypatch.setattr(m, "SEC_CLIENT", FakeSec())
    monkeypatch.setattr(m, "sec_ticker_map", lambda: {"AAA": "1"})
    monkeypatch.setattr(m, "OPENROUTER_API_KEY", "test-key")
    seen = {}

    def fake_chat(model, messages, temperature, max_tokens):
        seen["prompt"] = messages[-1]["content"]
        seen["system"] = messages[0]["content"]
        return "## Summary\nGrounded answer [SOURCE 1]."

    monkeypatch.setattr(m, "openrouter_chat", fake_chat)
    client = TestClient(m.app)
    res = client.post("/api/esg/analysis", json={"symbol": "aaa"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["analysis"].startswith("## Summary")
    assert body["sources"] and body["sources"][0]["form"] == "10-K"
    assert "[SOURCE 1 | AAA Annual report (10-K)" in seen["prompt"]
    assert "Never invent ESG scores" in seen["system"]

    docs = client.get("/api/documents", params={"symbol": "AAA"}).json()
    assert [d["form"] for d in docs["documents"]] == ["10-K"]
    assert docs["filings"]["symbol"] == "AAA"


def test_esg_without_any_provider_is_503(monkeypatch):
    monkeypatch.setattr(main, "OPENROUTER_API_KEY", None)
    monkeypatch.setattr(main, "EXTRA_PROVIDERS", ())
    assert TestClient(main.app).post("/api/esg/analysis", json={"symbol": "AAA"}).status_code == 503


def test_ai_features_accept_every_offered_choice(monkeypatch):
    """The picker sends "auto" or a backup provider; ESG used to reject anything but one model id."""
    monkeypatch.setattr(main, "OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(main, "EXTRA_PROVIDERS", ({"name": "Groq", "model": "openai/gpt-oss-120b", "key": "g"},))
    for choice in [None, "", "auto", "provider:Groq", main.OPENROUTER_MODEL]:
        assert main.check_ai_choice(choice) in {c["id"] for c in main.model_choices()} | {main.OPENROUTER_MODEL}
    with pytest.raises(main.HTTPException) as e:
        main.check_ai_choice("someone/else:free")
    assert e.value.status_code == 400


def test_forecast_verification_is_relative_for_large_revenue(monkeypatch):
    market = {"fundamentals": {"RevenueTTM": 478_834_000_000.0, "NetIncomeTTM": 132_175_000_000.0, "EPS": 8.98}}
    monkeypatch.setattr(main, "get_market_data", lambda s: market)
    out = main.forecast("AAPL", main.ForecastRequest(symbol="AAPL", revenue_growth=0.06, years=5))
    assert out["numerical_verification"]["verified"] is True
    assert out["numerical_verification"]["relative_error"] < 1e-12


def test_openrouter_sends_at_most_three_fallbacks_and_rotates_on_rate_limit(monkeypatch):
    monkeypatch.setattr(main, "OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(main, "OPENROUTER_FALLBACK_MODELS", tuple(f"m{i}:free" for i in range(6)))
    monkeypatch.setattr(main.time, "sleep", lambda s: None)
    sent = []

    class Resp:
        def __init__(self, status):
            self.status_code, self.headers = status, {}
        def raise_for_status(self):
            if self.status_code >= 400:
                raise main.requests.HTTPError(response=self)
        def json(self):
            return {"choices": [{"message": {"content": "ok"}}]} if self.status_code == 200 else {"error": "rate"}

    def fake_post(url, headers, json, timeout):
        sent.append(list(json["models"]))
        return Resp(429 if len(sent) == 1 else 200)

    monkeypatch.setattr(main.requests, "post", fake_post)
    assert main.openrouter_chat("primary", [{"role": "user", "content": "hi"}]) == "ok"
    assert sent == [["m0:free", "m1:free", "m2:free"], ["m3:free", "m4:free", "m5:free"]]


def test_bond_curve_is_real_and_convex():
    out = main.bond_calculate()
    curve = out["curve"]
    mid = next(p for p in curve if abs(p["yield"] - 0.0482) < 1e-12)
    assert mid["price"] == pytest.approx(out["price"])
    prices = [p["price"] for p in curve]
    assert all(a > b for a, b in zip(prices, prices[1:]))  # price falls as yield rises
    # Convexity: the true price sits above the duration line everywhere except at the yield itself.
    assert all(p["price"] >= p["duration_approx"] - 1e-9 for p in curve)
    near = [p for p in curve if abs(p["yield"] - 0.0482) <= 0.0051]
    assert all(abs(p["convexity_approx"] - p["price"]) < 0.5 for p in near)


def test_sec_user_agent_uses_contact_email(monkeypatch):
    import importlib, os
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "someone@example.org")
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    reloaded = importlib.reload(main)
    try:
        assert reloaded.SEC_UA == "FinAI Research Lab someone@example.org"
    finally:
        monkeypatch.delenv("SEC_CONTACT_EMAIL")
        importlib.reload(main)


def test_bond_endpoint_accepts_inputs_and_keeps_defaults():
    client = TestClient(main.app)
    default = client.post("/api/bonds/price").json()
    assert default["inputs"]["coupon"] == 0.045 and len(default["curve"]) == 25
    par = client.post("/api/bonds/price", json={"coupon": 0.05, "yield_rate": 0.05, "years": 5, "freq": 2}).json()
    assert par["price"] == pytest.approx(1000)  # coupon = yield prices at par
    assert client.post("/api/bonds/price", json={"freq": 3}).status_code == 422


def test_openrouter_retries_when_a_model_returns_no_content(monkeypatch):
    calls = []
    replies = [{"model": "a:free", "choices": [{"message": {"content": None}, "finish_reason": "length"}]},
               {"model": "b:free", "choices": [{"message": {"content": "Real answer"}, "finish_reason": "stop"}]}]

    class R:
        status_code = 200
        headers = {}
        def __init__(self, body): self.body = body
        def raise_for_status(self): pass
        def json(self): return self.body

    def post(url, headers, json, timeout):
        calls.append(dict(json))
        return R(replies[len(calls) - 1])

    monkeypatch.setattr(main, "OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(main, "OPENROUTER_FALLBACK_MODELS", ["a:free", "b:free"])
    monkeypatch.setattr(main.requests, "post", post)
    assert main.openrouter_chat("a:free", [{"role": "user", "content": "hi"}]) == "Real answer"
    assert len(calls) == 2 and "a:free" not in calls[1]["models"]


def test_openrouter_null_content_never_becomes_the_string_none():
    assert main._answer_text({"choices": [{"message": {"content": None}}]}) == ""


def test_judge_reports_no_score_when_rate_limited(monkeypatch):
    def limited(*a, **k):
        raise main.OpenRouterRateLimitError("429")
    monkeypatch.setattr(main, "openrouter_chat", limited)
    score, reason = main.judge("m", "q", "a", [], {})
    assert score is None and reason.startswith("Not verified")


def test_judge_reads_json_wrapped_in_prose_or_a_truncation_note(monkeypatch):
    monkeypatch.setattr(main, "openrouter_chat", lambda *a, **k: 'Here you go:\n```json\n{"score": 86, "reason": "Well supported."}\n```\n\n> Note: The model reached its output limit')
    assert main.judge("m", "q", "a", [], {}) == (86, "Well supported.")


def test_judge_without_a_score_is_not_a_zero(monkeypatch):
    monkeypatch.setattr(main, "openrouter_chat", lambda *a, **k: '{"reason": "fine"}')
    assert main.judge("m", "q", "a", [], {})[0] is None


def test_rate_limited_openrouter_falls_over_to_an_extra_provider(monkeypatch):
    def limited(*a, **k):
        raise main.OpenRouterRateLimitError("free daily cap")
    seen = []
    monkeypatch.setattr(main, "_openrouter_only", limited)
    monkeypatch.setattr(main, "EXTRA_PROVIDERS", [{"name": "Groq", "base_url": "x", "key": "k", "model": "gpt-oss"}])
    monkeypatch.setattr(main, "provider_chat", lambda p, *a, **k: seen.append(p["name"]) or "from groq")
    assert main.openrouter_chat("m", []) == "from groq"
    assert main.last_provider() == "Groq · gpt-oss"


def test_answer_check_prefers_the_independent_provider(monkeypatch):
    order = []
    monkeypatch.setattr(main, "_openrouter_only", lambda *a, **k: order.append("OpenRouter") or "x")
    monkeypatch.setattr(main, "EXTRA_PROVIDERS", [{"name": "Groq", "base_url": "x", "key": "k", "model": "g"}])
    monkeypatch.setattr(main, "provider_chat", lambda *a, **k: order.append("Groq") or '{"score": 90, "reason": "ok"}')
    score, reason = main.judge("google/gemma-4-31b-it:free", "q", "a", [], {})
    assert order == ["Groq"] and score == 90 and "Checked by Groq" in reason


def test_without_extra_providers_the_check_uses_a_different_model(monkeypatch):
    used = []
    monkeypatch.setattr(main, "EXTRA_PROVIDERS", [])
    monkeypatch.setattr(main, "_openrouter_only", lambda model, *a, **k: used.append(model) or '{"score": 70, "reason": "ok"}')
    main.judge("google/gemma-4-31b-it:free", "q", "a", [], {})
    assert used and used[0] != "google/gemma-4-31b-it:free"


def test_rate_limit_message_suggests_a_groq_key_when_none_is_set(monkeypatch):
    def limited(*a, **k):
        raise main.OpenRouterRateLimitError("free daily cap")
    monkeypatch.setattr(main, "_openrouter_only", limited)
    monkeypatch.setattr(main, "EXTRA_PROVIDERS", [])
    with pytest.raises(main.OpenRouterRateLimitError, match="GROQ_API_KEY"):
        main.openrouter_chat("m", [])


def _facts(**tags):
    return {"facts": {"us-gaap": {t: {"units": {"USD": rows}} for t, rows in tags.items()}}}


def test_total_debt_adds_current_portion_at_the_same_date():
    f = _facts(LongTermDebtNoncurrent=[{"end": "2026-09-30", "filed": "2026-11-01", "val": 70e9}],
               LongTermDebtCurrent=[{"end": "2026-09-30", "filed": "2026-11-01", "val": 8e9}, {"end": "2025-09-30", "filed": "2025-11-01", "val": 99e9}])
    assert main.total_debt_sec(f) == 78e9


def test_total_debt_never_reports_only_the_current_portion():
    f = _facts(LongTermDebt=[{"end": "2026-06-30", "filed": "2026-08-01", "val": 40e9}],
               LongTermDebtCurrent=[{"end": "2026-09-30", "filed": "2026-11-01", "val": 0.5e9}])
    assert main.total_debt_sec(f) == 40e9


@pytest.mark.parametrize("raw,want", [
    ("Up (Source\u202f1).", "Up [SOURCE 1]."),
    ("Up [Source 1].", "Up [SOURCE 1]."),
    ("x (Source 9, 10)", "x [SOURCE 9][SOURCE 10]"),
    ("x (Sources 15–17)", "x [SOURCE 15][SOURCE 16][SOURCE 17]"),
    ("x [SOURCE 1, SOURCE 5]", "x [SOURCE 1][SOURCE 5]"),
    ("x (deal model)", "x [DEAL MODEL]"),
    ("x [deal model]", "x [DEAL MODEL]"),
    ("x [Source 2, deal model]", "x [SOURCE 2][DEAL MODEL]"),
    ("x (S3)", "x [SOURCE 3]"),
    ("x (see Source 1 for detail)", "x (see Source 1 for detail)"),
    ("growth (2024) was fine", "growth (2024) was fine"),
    ("x [link](https://a.b)", "x [link](https://a.b)"),
    ("cash (\u202f[SOURCE 1]).", "cash [SOURCE 1]."),
    ("undrawn ([SOURCE 2], [SOURCE 3], [SOURCE 4]).", "undrawn [SOURCE 2][SOURCE 3][SOURCE 4]."),
    ("entity ([DEAL MODEL]).", "entity [DEAL MODEL]."),
    ("as noted (see [SOURCE 1] and others)", "as noted (see [SOURCE 1] and others)"),
])
def test_normalize_citations(raw, want):
    assert main.normalize_citations(raw, 20) == want


def test_normalize_drops_numbers_beyond_the_sources():
    assert main.normalize_citations("x (Source 3, 40)", 5) == "x [SOURCE 3]"


def test_fit_messages_trims_passages_evenly_and_keeps_every_source():
    passages = "\n\n".join(f"[SOURCE {i} | X 10-K | passage {i}]\n" + ("word " * 800) for i in range(1, 6))
    user = f"QUESTION: q\n\nEVIDENCE:\n{passages}\n\n[END OF EVIDENCE]\n\nWrite the answer: what?"
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": user}]
    fitted = main.fit_messages(msgs, 6000)
    text = fitted[1]["content"]
    assert sum(len(m["content"]) for m in fitted) <= 6000 + 200
    assert all(f"[SOURCE {i} |" in text for i in range(1, 6))
    assert text.endswith("[END OF EVIDENCE]\n\nWrite the answer: what?") and fitted[0]["content"] == "sys"
    assert main.fit_messages(msgs, 10**6) is msgs


def test_fit_messages_works_on_a_real_context_block():
    chunk = {"document_id": "d", "filename": "f.htm", "text": "risk " * 2000, "source": "SEC EDGAR", "form": "10-K", "filing_date": "2026-01-01", "chunk_index": 1, "chunk_count": 2}
    user = "EVIDENCE:\n" + main.context_block([chunk, {**chunk, "chunk_index": 2}]) + "\n\nInstructions: cite everything."
    out = main.fit_messages([{"role": "user", "content": user}], 4000)[0]["content"]
    assert len(out) < 4200 and out.endswith("Instructions: cite everything.") and "[SOURCE 2 |" in out


COMPANIES = [{"ticker": "AAPL", "name": "Apple Inc.", "cik": "1"}, {"ticker": "MSFT", "name": "MICROSOFT CORP", "cik": "2"},
             {"ticker": "APP", "name": "AppLovin Corp", "cik": "3"}, {"ticker": "BRK-B", "name": "BERKSHIRE HATHAWAY INC", "cik": "4"},
             {"ticker": "BRK-A", "name": "BERKSHIRE HATHAWAY INC", "cik": "4"}, {"ticker": "PINEAPP", "name": "Pineapple Energy", "cik": "5"}]


@pytest.fixture
def companies(monkeypatch):
    monkeypatch.setattr(main._sec_company_list, "cache", COMPANIES, raising=False)
    monkeypatch.delattr(main.sec_ticker_map, "cache", raising=False)


def test_search_companies_ranks_ticker_then_name(companies):
    assert [c["ticker"] for c in main.search_companies("aapl")] == ["AAPL"]
    assert [c["ticker"] for c in main.search_companies("app")][:2] == ["APP", "AAPL"]  # exact ticker beats name
    assert main.search_companies("microsoft")[0] == {"ticker": "MSFT", "name": "Microsoft Corp"}
    assert [c["ticker"] for c in main.search_companies("berkshire")] == ["BRK-B"]  # one row per company
    assert [c["ticker"] for c in main.search_companies("brk.a")] == ["BRK-A"]  # exact share class kept
    assert main.search_companies("   ") == [] and main.sec_ticker_map()["MSFT"] == "2"


def test_search_endpoint_includes_library(companies, isolated_library):
    isolated_library.add_report(b"%PDF", kind="esg", title="MSFT · ESG assessment", filename="FinAI_MSFT_ESG.pdf", symbols=["MSFT"])
    d = TestClient(main.app).get("/api/search", params={"q": "msft"}).json()
    assert d["companies"][0]["ticker"] == "MSFT" and d["reports"][0]["title"] == "MSFT · ESG assessment"


def test_overview_reports_providers_and_tolerates_market_outage(monkeypatch):
    def boom(*a, **k): raise main.HTTPException(502, "down")
    monkeypatch.setattr(main, "yahoo_chart", boom)
    monkeypatch.setitem(main._OVERVIEW_CACHE, "data", None)
    d = TestClient(main.app).get("/api/overview").json()
    assert all(m["error"] == "Market data unavailable" for m in d["markets"])
    names = [p["name"] for p in d["status"]["providers"]]
    assert names[0] == "OpenRouter" and "Groq" in names and all("key" not in p for p in d["status"]["providers"])
    assert d["library"]["reports"] == 0


def test_model_labels_are_readable():
    assert main.model_label("google/gemma-4-31b-it:free") == "Gemma 4 31B"
    assert main.model_label("nvidia/nemotron-3-super-120b-a12b:free") == "Nemotron 3 Super 120B"
    assert main.model_label("openai/gpt-oss-120b") == "GPT OSS 120B"


def test_model_choices_start_with_automatic_and_list_backups(monkeypatch):
    monkeypatch.setattr(main, "EXTRA_PROVIDERS", [{"name": "Groq", "model": "openai/gpt-oss-120b", "key": "k", "base_url": "x"}])
    monkeypatch.setattr(main, "OPENROUTER_API_KEY", "k")
    ids = [c["id"] for c in main.model_choices()]
    assert ids[0] == "auto" and main.OPENROUTER_MODEL in ids and "provider:Groq" in ids
    assert main.resolve_model_choice("auto") == (main.OPENROUTER_MODEL, None)
    assert main.resolve_model_choice("provider:Groq") == (main.OPENROUTER_MODEL, "Groq")
    assert main.resolve_model_choice("provider:Nope") == (main.OPENROUTER_MODEL, None)
    d = TestClient(main.app).get("/api/models").json()
    assert d["default_model"] == "auto" and all("key" not in c for c in d["models"])


def test_picking_a_backup_provider_tries_it_first(monkeypatch):
    calls = []
    groq = {"name": "Groq", "model": "gpt-oss", "key": "k", "base_url": "x"}
    monkeypatch.setattr(main, "EXTRA_PROVIDERS", [groq])
    monkeypatch.setattr(main, "OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(main, "_openrouter_only", lambda *a, **k: calls.append("OpenRouter") or "or")
    monkeypatch.setattr(main, "provider_chat", lambda p, *a, **k: calls.append(p["name"]) or "groq")
    assert main.openrouter_chat("provider:Groq", [{"role": "user", "content": "q"}]) == "groq"
    assert main.last_provider() == "Groq · gpt-oss" and calls == ["Groq"]
    calls.clear()
    assert main.openrouter_chat("auto", [{"role": "user", "content": "q"}]) == "or" and calls == ["OpenRouter"]


def test_financial_health_checks():
    base = {"label": "FY2025", "current_ratio": 1.2, "cash": 50.0, "debt": 40.0, "current_assets": 120.0, "current_liabilities": 100.0, "long_term_assets": 300.0,
            "long_term_liabilities": 150.0, "equity": 170.0, "debt_to_equity": 40 / 170, "ocf_to_debt": 1.5, "interest_cover": 20.0, "fcf": 30.0, "runway_years": None}
    older = {**base, "label": "FY2021", "debt_to_equity": 0.6}
    checks = {c["key"]: c for c in main.health_checks([older, base])}
    assert all(c["ok"] for c in checks.values())
    burning = {**base, "fcf": -20.0, "runway_years": 2.5, "current_assets": 80.0, "current_ratio": 0.8, "equity": -5.0, "debt_to_equity": None, "interest_cover": None}
    checks = {c["key"]: c for c in main.health_checks([older, burning])}
    assert checks["runway"]["ok"] and "2.5 years" in checks["runway"]["detail"]
    assert checks["debt_level"]["ok"] is None and "negative" in checks["debt_level"]["detail"]   # not a fail: not meaningful
    assert checks["interest"]["ok"] is None


def test_financials_include_health_and_bank_note(monkeypatch):
    monkeypatch.setattr(main, "sec_companyfacts", lambda s: FACTS)   # no current assets/liabilities, like a bank
    h = main.financial_statements("tst")["health"]
    assert h["note"] and all(c["ok"] is None for c in h["checks"] if c["key"] in ("short_term", "debt_level", "runway"))


def test_debt_follows_a_tag_switch(monkeypatch):
    """Coca-Cola moved from LongTermDebtNoncurrent to the lease-inclusive tags in 2024; debt must not drop to zero."""
    facts = {"entityName": "Switch Co", "facts": {"us-gaap": {
        "Revenues": {"units": {"USD": [fact(100, "2023-12-31", "2023-01-01"), fact(110, "2024-12-31", "2024-01-01")]}},
        "NetIncomeLoss": {"units": {"USD": [fact(10, "2023-12-31", "2023-01-01"), fact(11, "2024-12-31", "2024-01-01")]}},
        "StockholdersEquity": {"units": {"USD": [fact(50, "2023-12-31"), fact(55, "2024-12-31")]}},
        "LongTermDebtNoncurrent": {"units": {"USD": [fact(40, "2023-12-31")]}},
        "LongTermDebtAndCapitalLeaseObligations": {"units": {"USD": [fact(42, "2024-12-31")]}},
        "LongTermDebtAndCapitalLeaseObligationsCurrent": {"units": {"USD": [fact(3, "2024-12-31")]}},
    }}}
    monkeypatch.setattr(main, "sec_companyfacts", lambda s: facts)
    years = main.financial_statements("sw")["health"]["years"]
    assert [y["debt"] for y in years] == [40, 45]
    assert main.total_debt_sec(facts) == 45


def test_change_is_the_daily_move_not_the_chart_range(monkeypatch):
    # On the 1y chart Yahoo's chartPreviousClose is a year ago; "change" must use yesterday's close.
    meta = {"regularMarketPrice": 110.0, "chartPreviousClose": 50.0}
    assert main.previous_close("X", meta, [90.0, 100.0, 110.0], "1d") == 100.0
    assert main.previous_close("X", {**meta, "previousClose": 104.0}, [], "5m") == 104.0
    # Weekly bars: one extra request for recent daily closes
    monkeypatch.setattr(main, "yahoo_chart", lambda s, r, i: {"indicators": {"quote": [{"close": [95.0, None, 99.0, 110.0]}]}})
    assert main.previous_close("X", meta, [60.0, 80.0, 110.0], "1wk") == 99.0


def test_logo_proxy_caches_hits_and_misses(monkeypatch):
    calls = []
    class R:
        def __init__(self, code, body, kind): self.status_code, self.content, self.headers = code, body, {"content-type": kind}
    def fake_get(url, **kw):
        calls.append(url)
        return R(200, b"\\x89PNG", "image/png") if "LOGOA" in url else R(404, b"nf", "text/html")
    monkeypatch.setattr(main.requests, "get", fake_get)
    main._logos.clear()
    c = TestClient(main.app)
    assert c.get("/api/logo/logoa").status_code == 200
    assert c.get("/api/logo/LOGOA").headers["content-type"] == "image/png"
    assert c.get("/api/logo/NOPE").status_code == 404
    assert c.get("/api/logo/NOPE").status_code == 404
    assert len(calls) == 2  # one upstream request per symbol
    assert c.get("/api/logo/bad$sym").status_code == 400


class _Resp:
    def __init__(self, code, body=None):
        self.status_code, self._body = code, body
    def json(self):
        return self._body
    def raise_for_status(self):
        if self.status_code >= 400:
            raise main.requests.HTTPError(str(self.status_code))


def _sec_setup(monkeypatch, responses):
    """Point the SEC fetcher at a scripted list of responses; returns the call log."""
    calls = []
    def fake_get(url, **kw):
        calls.append(url)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(main, "sec_ticker_map", lambda: {"ZZZ": "0000000001"})
    monkeypatch.setattr(main.requests, "get", fake_get)
    monkeypatch.setattr(main.time, "sleep", lambda s: None)
    main._sec_facts.clear()
    return calls


def test_sec_outage_is_reported_as_temporary_not_as_missing_data(monkeypatch):
    _sec_setup(monkeypatch, [_Resp(429), main.requests.Timeout(), _Resp(503)])
    r = TestClient(main.app).get("/api/financials/ZZZ")
    assert r.status_code == 503
    assert "try again" in r.json()["detail"] and "Upload" not in r.json()["detail"]


def test_sec_retries_then_caches(monkeypatch):
    calls = _sec_setup(monkeypatch, [_Resp(429), _Resp(200, {"facts": {"us-gaap": {}}})])
    assert main.sec_companyfacts("ZZZ") == {"facts": {"us-gaap": {}}}
    assert main.sec_companyfacts("zzz") == {"facts": {"us-gaap": {}}}
    assert len(calls) == 2  # one retry, then served from the cache


def test_company_without_xbrl_is_still_a_404(monkeypatch):
    _sec_setup(monkeypatch, [_Resp(404)])
    r = TestClient(main.app).get("/api/financials/ZZZ")
    assert r.status_code == 404 and "No SEC XBRL" in r.json()["detail"]


def test_market_data_survives_an_sec_outage(monkeypatch):
    monkeypatch.setattr(main, "sec_companyfacts", lambda s: (_ for _ in ()).throw(main.SecUnavailable("HTTP 503")))
    monkeypatch.setattr(main, "yahoo_chart", lambda s, r, i: {"meta": {"regularMarketPrice": 10.0, "previousClose": 9.0, "currency": "USD", "longName": "Zed"},
                                                             "timestamp": [1, 2], "indicators": {"quote": [{"close": [9.0, 10.0], "volume": [5, 6]}]}})
    monkeypatch.setattr(main, "beta_from_history", lambda s: {"value": None})
    d = main.get_market_data("ZZZ", "1y")
    assert d["quote"]["price"] == 10.0 and d["fundamentals"]["RevenueTTM"] is None


def test_quote_for_the_sidebar_card(monkeypatch):
    calls = []
    def fake_chart(s, r, i):
        calls.append((s, r, i))
        return {"meta": {"regularMarketPrice": 110.0, "longName": "Quote Co", "fullExchangeName": "NasdaqGS", "currency": "USD"},
                "indicators": {"quote": [{"close": [95.0, 100.0, 110.0]}]}}
    monkeypatch.setattr(main, "yahoo_chart", fake_chart)
    monkeypatch.setattr(main, "sec_companyfacts", lambda s: {"facts": {"dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
        {"val": 1000, "end": "2026-10-01", "filed": "2026-10-20", "form": "10-Q", "fy": 2026, "fp": "Q3"}]}}}}})
    c = TestClient(main.app)
    q = c.get("/api/quote/qtco").json()
    assert q["symbol"] == "QTCO" and q["name"] == "Quote Co" and q["exchange"] == "NasdaqGS"
    assert q["price"] == 110.0 and q["change_percent"] == pytest.approx(10.0)  # vs yesterday's 100, not the 5-day start
    assert q["market_cap"] == pytest.approx(110_000.0)
    c.get("/api/quote/QTCO")
    assert len(calls) == 1  # cached for a minute
    assert c.get("/api/quote/bad$sym").status_code == 400


# ---------------------------------------------------------------- a Gemini key instead of OpenRouter
GEMINI = {"name": "Google Gemini", "base_url": "https://g.example/openai", "key": "k", "model": "gemini-3.8-flash", "reasoning_effort": "low"}


class _Reply:
    def __init__(self, status, content="ok"):
        self.status_code, self.ok, self.text = status, status < 400, "overloaded"
        self._body = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}

    def json(self):
        return self._body


def test_gemini_gets_low_thinking_and_no_temperature(monkeypatch):
    """Gemini 3.5+ deprecates temperature, and its thinking counts against max_tokens."""
    sent = []
    monkeypatch.setattr(main.requests, "post", lambda url, json=None, **k: sent.append(json) or _Reply(200))
    main.provider_chat(GEMINI, [{"role": "user", "content": "q"}], temperature=0.08, max_tokens=1024)
    main.provider_chat({**GEMINI, "name": "Groq", "model": "openai/gpt-oss-120b", "reasoning_effort": None}, [], temperature=0.08)
    assert "temperature" not in sent[0] and sent[0]["reasoning_effort"] == "low" and sent[0]["max_tokens"] == 1024
    assert sent[1]["temperature"] == 0.08 and "reasoning_effort" not in sent[1]
    assert main.takes_temperature("gemini-2.5-flash") and not main.takes_temperature("gemini-4-neon")


def test_overloaded_provider_is_retried(monkeypatch):
    monkeypatch.setattr(main, "PROVIDER_RETRY_WAITS", (0, 0))
    replies = [_Reply(503), _Reply(200, "answer")]
    monkeypatch.setattr(main.requests, "post", lambda *a, **k: replies.pop(0))
    assert main.provider_chat(GEMINI, []) == "answer"
    monkeypatch.setattr(main.requests, "post", lambda *a, **k: _Reply(503))
    with pytest.raises(RuntimeError, match="overloaded"):
        main.provider_chat(GEMINI, [])


def test_a_gemini_key_alone_runs_the_ai(monkeypatch):
    """No OpenRouter key: Gemini answers, and nothing tells the user OpenRouter is missing."""
    monkeypatch.setattr(main, "OPENROUTER_API_KEY", None)
    monkeypatch.setattr(main, "EXTRA_PROVIDERS", [GEMINI])
    d = main.models()
    assert d["message"] is None and d["primary"] == "Google Gemini"
    assert "Google Gemini" in d["models"][0]["detail"] and "OpenRouter" not in str(d["models"])
    assert main.check_ai_choice("auto") == "auto"
    monkeypatch.setattr(main, "provider_chat", lambda p, *a, **k: f"from {p['name']}")
    assert main.openrouter_chat("auto", []) == "from Google Gemini"

    def down(*a, **k):
        raise RuntimeError("Google Gemini is overloaded right now (HTTP 503). Try again in a minute.")
    monkeypatch.setattr(main, "provider_chat", down)
    with pytest.raises(RuntimeError) as e:
        main.openrouter_chat("auto", [])
    assert "overloaded" in str(e.value) and "OPENROUTER" not in str(e.value)
    monkeypatch.setattr(main, "_index_snapshot", lambda *a: {"error": "offline in tests"})
    roles = {p["name"]: p["role"] for p in main.overview()["status"]["providers"]}
    assert roles["Google Gemini"] == "main" and roles["OpenRouter"] == "unused"


def test_blank_sec_contact_email_still_sends_a_user_agent(monkeypatch):
    """SEC_CONTACT_EMAIL left empty: a placeholder agent is sent, and the setup panel flags it."""
    assert main.sec_user_agent("") == "FinAI Research Lab contact@example.com"
    assert main.sec_user_agent("me@uni.ie") == "FinAI Research Lab me@uni.ie"
    assert main.sec_user_agent("me@uni.ie", "Custom Agent x@y.z") == "Custom Agent x@y.z"
    monkeypatch.setattr(main, "SEC_CONTACT_EMAIL", "")
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setattr(main, "_index_snapshot", lambda *a: {"error": "offline in tests"})
    assert main.overview()["status"]["sec_contact_set"] is False
