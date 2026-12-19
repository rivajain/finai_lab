"""M&A deal analysis: purchase price, accretion/dilution, breakeven synergies and financial diligence.

Pure functions over plain dicts so they can be tested without the network. Inputs come from
get_market_data (price, shares, debt, cash, net income, revenue) and financial_statements (history).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


def _num(v) -> Optional[float]:
    """Finite float or None, so missing or non-numeric provider values never reach the arithmetic."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def company_snapshot(market: Dict[str, Any]) -> Dict[str, Any]:
    """The fields the deal model needs, from get_market_data's output; shares fall back to market cap / price."""
    f = market.get("fundamentals") or {}
    q = market.get("quote") or {}
    price = _num(q.get("price"))
    shares = _num(f.get("SharesOutstanding"))
    if shares is None and price and _num(f.get("MarketCapitalization")):
        shares = _num(f.get("MarketCapitalization")) / price
    return {
        "symbol": market.get("symbol"), "name": f.get("Name") or market.get("symbol"), "currency": f.get("Currency") or "USD",
        "price": price, "shares": shares, "market_cap": _num(f.get("MarketCapitalization")),
        "debt": _num(f.get("Debt")) or 0.0, "cash": _num(f.get("Cash")) or 0.0,
        "revenue": _num(f.get("RevenueTTM")), "net_income": _num(f.get("NetIncomeTTM")), "fcf": _num(f.get("FCF")),
        "operating_margin": _num(f.get("OperatingMarginTTM")), "eps": _num(f.get("EPS")), "pe": _num(f.get("PERatio")),
        "tax_rate": _num(f.get("EffectiveTaxRate")),
    }


def _pro_forma(a, t, premium, stock_pct, synergies, kd, tax):
    """First-year pro forma figures for one set of deal terms.

        offer price      = target price x (1 + premium)
        equity value     = offer price x target shares
        new shares       = stock-funded part / acquirer price
        after-tax cost   = cash-funded part x cost of debt x (1 - tax)
        pro forma EPS    = (acquirer NI + target NI + synergies x (1 - tax) - after-tax cost)
                           / (acquirer shares + new shares)
        accretion        = pro forma EPS / acquirer standalone EPS - 1
    """
    offer = t["price"] * (1 + premium)
    equity_value = offer * t["shares"]
    stock = equity_value * stock_pct
    cash = equity_value - stock
    new_shares = stock / a["price"]
    interest_after_tax = cash * kd * (1 - tax)
    synergies_after_tax = synergies * (1 - tax)
    pf_ni = a["net_income"] + t["net_income"] + synergies_after_tax - interest_after_tax
    pf_shares = a["shares"] + new_shares
    standalone_eps = a["net_income"] / a["shares"]
    pf_eps = pf_ni / pf_shares
    return {"offer": offer, "equity_value": equity_value, "stock": stock, "cash": cash, "new_shares": new_shares,
            "interest_after_tax": interest_after_tax, "synergies_after_tax": synergies_after_tax,
            "pf_net_income": pf_ni, "pf_shares": pf_shares, "standalone_eps": standalone_eps, "pf_eps": pf_eps,
            "accretion": pf_eps / standalone_eps - 1}


def breakeven_synergies(a, t, premium, stock_pct, kd, tax) -> float:
    """Pre-tax annual synergies at which pro forma EPS equals the acquirer's standalone EPS."""
    p = _pro_forma(a, t, premium, stock_pct, 0.0, kd, tax)
    need = p["standalone_eps"] * p["pf_shares"] - (a["net_income"] + t["net_income"] - p["interest_after_tax"])
    return max(0.0, need / (1 - tax))


def deal_analysis(a: Dict[str, Any], t: Dict[str, Any], *, premium: float, stock_pct: float, synergies: float,
                  cost_of_debt: float, tax_rate: Optional[float] = None) -> Dict[str, Any]:
    """Full deal analysis for the M&A page.

    Returns the purchase price and enterprise value, EPS accretion/dilution (_pro_forma), the
    breakeven synergies, pro forma leverage (net debt / free cash flow), a premium x stock-mix
    sensitivity grid, accretion as synergies rise, and warnings (loss-making companies, different
    currencies, very large deals). The tax rate defaults to the acquirer's effective rate (21% if
    unknown). Fees, integration costs and purchase-price amortisation are excluded.
    Self-check: at the breakeven synergies, accretion must be zero.
    """
    missing = [f"{c['symbol']} {k}" for c in (a, t) for k in ("price", "shares", "net_income") if c.get(k) is None]
    if missing:
        raise ValueError("Missing data needed for the deal model: " + ", ".join(missing))
    tax = tax_rate if tax_rate is not None else (a.get("tax_rate") if a.get("tax_rate") is not None and 0 <= a["tax_rate"] < 0.5 else 0.21)
    warnings: List[str] = []
    if a["net_income"] <= 0:
        warnings.append(f"{a['symbol']} has negative net income, so EPS accretion/dilution is not meaningful.")
    if t["net_income"] <= 0:
        warnings.append(f"{t['symbol']} is loss-making, so the P/E paid cannot be computed and the deal dilutes earnings before synergies.")
    if a["currency"] != t["currency"]:
        warnings.append(f"Currencies differ ({a['currency']} vs {t['currency']}); figures are not converted.")
    p = _pro_forma(a, t, premium, stock_pct, synergies, cost_of_debt, tax)
    net_debt_t = t["debt"] - t["cash"]
    ev = p["equity_value"] + net_debt_t
    if a["market_cap"] and p["equity_value"] > 0.5 * a["market_cap"]:
        warnings.append(f"The purchase price is {p['equity_value'] / a['market_cap']:.0%} of {a['symbol']}'s market value: a transformational deal; financing and integration risk dominate.")
    be = breakeven_synergies(a, t, premium, stock_pct, cost_of_debt, tax)
    pf_net_debt = a["debt"] + t["debt"] + p["cash"] - a["cash"] - t["cash"]
    pf_fcf = (a["fcf"] or 0) + (t["fcf"] or 0) + p["synergies_after_tax"] - p["interest_after_tax"]

    premiums = [0.10, 0.20, 0.30, 0.40, 0.50]
    mixes = [0.0, 0.25, 0.5, 0.75, 1.0]
    grid = [{"premium": pr, **{f"stock_{m:.2f}": _pro_forma(a, t, pr, m, synergies, cost_of_debt, tax)["accretion"] for m in mixes}} for pr in premiums]
    top = max(be * 2, synergies * 1.5, (t["revenue"] or 0) * 0.02, 1.0)
    curve = [{"synergies": top * i / 10, "accretion": _pro_forma(a, t, premium, stock_pct, top * i / 10, cost_of_debt, tax)["accretion"]} for i in range(11)]

    # Independent check: at the breakeven synergies, accretion must be zero (unless already accretive at zero).
    at_be = _pro_forma(a, t, premium, stock_pct, be, cost_of_debt, tax)["accretion"]
    check_ok = abs(at_be) < 1e-9 or (be == 0 and at_be >= -1e-9)

    return {
        "acquirer": a, "target": t,
        "assumptions": {"premium": premium, "stock_pct": stock_pct, "cash_pct": 1 - stock_pct, "synergies": synergies,
                        "cost_of_debt": cost_of_debt, "tax_rate": tax,
                        "financing": "Cash portion funded with new debt at the cost of debt; stock portion issued at the acquirer's current price."},
        "deal": {
            "offer_price": p["offer"], "equity_value": p["equity_value"], "enterprise_value": ev, "target_net_debt": net_debt_t,
            "ev_to_revenue": ev / t["revenue"] if t["revenue"] else None,
            "pe_paid": p["offer"] / (t["net_income"] / t["shares"]) if t["net_income"] > 0 else None,
            "cash_consideration": p["cash"], "stock_consideration": p["stock"], "new_shares": p["new_shares"],
            "target_ownership": p["new_shares"] / p["pf_shares"],
        },
        "accretion": {
            "standalone_eps": p["standalone_eps"], "pro_forma_eps": p["pf_eps"], "accretion": p["accretion"],
            "pro_forma_net_income": p["pf_net_income"], "pro_forma_shares": p["pf_shares"],
            "after_tax_synergies": p["synergies_after_tax"], "after_tax_interest": p["interest_after_tax"],
            "breakeven_synergies": be,
            "verdict": "accretive" if p["accretion"] > 0.0005 else "dilutive" if p["accretion"] < -0.0005 else "neutral",
        },
        "pro_forma": {"net_debt": pf_net_debt, "fcf": pf_fcf, "net_debt_to_fcf": pf_net_debt / pf_fcf if pf_fcf > 0 else None},
        "sensitivity": {"premiums": premiums, "stock_mixes": mixes, "rows": grid},
        "synergy_curve": curve,
        "warnings": warnings,
        "numerical_verification": {"verified": check_ok, "accretion_at_breakeven": at_be},
    }


# ---------------------------------------------------------------- financial diligence

def _row(statements, key):
    for sec in statements.get("sections") or []:
        for r in sec.get("rows") or []:
            if r.get("key") == key or r.get("label") == key:
                return r.get("values") or []
    return []


def financial_diligence(statements: Dict[str, Any]) -> Dict[str, Any]:
    """Five-year history plus plain-language findings for one company."""
    years = [y.get("label") if isinstance(y, dict) else y for y in statements.get("fiscal_years") or []]
    def series(*keys):
        for k in keys:
            v = _row(statements, k)
            if v:
                return [_num(x) for x in v]
        return [None] * len(years)
    rev, ni, fcf = series("revenue", "Revenue"), series("net_income", "Net income"), series("fcf", "Free cash flow")
    op, gp = series("operating_income", "Operating income"), series("gross_profit", "Gross profit")
    debt, cash, equity = series("long_term_debt", "Long-term debt"), series("cash", "Cash and equivalents"), series("equity", "Shareholders' equity")
    rows = []
    for i, y in enumerate(years):
        r = rev[i] if i < len(rev) else None
        def ratio(x):
            v = x[i] if i < len(x) else None
            return v / r if v is not None and r else None
        prev = rev[i - 1] if i and i - 1 < len(rev) else None
        nd = (debt[i] or 0) - (cash[i] or 0) if i < len(debt) and (debt[i] is not None or cash[i] is not None) else None
        rows.append({"year": y, "revenue": r, "growth": (r / prev - 1) if r and prev else None,
                     "gross_margin": ratio(gp), "operating_margin": ratio(op), "net_margin": ratio(ni), "fcf_margin": ratio(fcf),
                     "fcf_conversion": (fcf[i] / ni[i]) if i < len(fcf) and fcf[i] is not None and ni[i] else None,
                     "net_debt": nd, "debt_to_equity": (debt[i] / equity[i]) if i < len(debt) and debt[i] is not None and equity[i] else None})
    findings: List[Dict[str, str]] = []
    valid = [r for r in rows if r["revenue"]]
    if len(valid) >= 2:
        first, last = valid[0], valid[-1]
        n = len(valid) - 1
        cagr = (last["revenue"] / first["revenue"]) ** (1 / n) - 1 if first["revenue"] > 0 and last["revenue"] > 0 else None
        if cagr is not None:
            findings.append({"level": "good" if cagr > 0.05 else "watch" if cagr < 0 else "info",
                             "text": f"Revenue grew {cagr:.1%} a year over {n} years ({first['year']}–{last['year']})."})
        if last["growth"] is not None and last["growth"] < 0:
            findings.append({"level": "watch", "text": f"Revenue fell {abs(last['growth']):.1%} in the latest year."})
        if first["operating_margin"] is not None and last["operating_margin"] is not None:
            d = last["operating_margin"] - first["operating_margin"]
            if abs(d) >= 0.02:
                findings.append({"level": "good" if d > 0 else "watch",
                                 "text": f"Operating margin {'expanded' if d > 0 else 'compressed'} by {abs(d) * 100:.1f} points to {last['operating_margin']:.1%}."})
        conv = [r["fcf_conversion"] for r in valid if r["fcf_conversion"] is not None]
        if conv:
            avg = sum(conv) / len(conv)
            findings.append({"level": "good" if avg >= 0.9 else "watch" if avg < 0.7 else "info",
                             "text": f"Free cash flow averaged {avg:.0%} of net income: earnings {'convert well' if avg >= 0.9 else 'convert only partly' if avg < 0.7 else 'mostly convert'} into cash."})
        if last["fcf_margin"] is not None and last["fcf_margin"] < 0:
            findings.append({"level": "watch", "text": "Free cash flow was negative in the latest year."})
        if last["net_debt"] is not None and valid[0]["net_debt"] is not None:
            rise = last["net_debt"] - valid[0]["net_debt"]
            # Material only: the rise must be large next to revenue, not just in percentage terms.
            if rise > 0.15 * last["revenue"] and last["net_debt"] > 0:
                findings.append({"level": "watch", "text": f"Net debt rose by {rise / 1e9:,.1f}B over the period, to {last['net_debt'] / 1e9:,.1f}B ({last['net_debt'] / last['revenue']:.0%} of a year's revenue)."})
    if not findings:
        findings.append({"level": "info", "text": "Not enough SEC history to assess trends."})
    return {"years": years, "rows": rows, "findings": findings}
