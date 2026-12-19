"""Who runs the company and who is buying or selling it, from SEC ownership filings.

* Forms 3/4/5 (insiders): every officer, director and 10% owner must report trades within two business
  days. They give the current leadership roster (name, title, director or officer), what each person owns,
  and every trade with its type, size, price and whether it was pre-planned under a Rule 10b5-1 plan.
* Schedules 13D/13G (major holders): anyone owning more than 5% of a class must file. SEC made these
  machine-readable (XML) in December 2024; older filings are free text and are not parsed.

Everything here is parsed from the filings themselves. Nothing is estimated.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
INSIDER_FORMS = ("3", "4", "5", "3/A", "4/A", "5/A")
HOLDER_FORMS = ("SCHEDULE 13G", "SCHEDULE 13G/A", "SCHEDULE 13D", "SCHEDULE 13D/A")
MAX_INSIDER_FILINGS = 90          # enough for a year of trades at a large company, ~10s of SEC requests
ROSTER_DAYS = 395                 # directors and officers file at least yearly (annual awards); older names have usually left
TRADE_DAYS = 365

# SEC transaction codes, in plain English. "signal" is how much the trade says about the insider's view.
CODES = {
    "P": ("Open-market buy", "buy", "strong"),
    "S": ("Open-market sale", "sell", "weak"),
    "A": ("Award / grant", "award", "none"),
    "M": ("Option exercise", "exercise", "none"),
    "X": ("Option exercise", "exercise", "none"),
    "F": ("Shares withheld for tax", "tax", "none"),
    "G": ("Gift", "gift", "none"),
    "D": ("Returned to company", "other", "none"),
    "C": ("Conversion", "other", "none"),
    "J": ("Other", "other", "none"),
    "W": ("Inheritance", "other", "none"),
}


def _text(node: Optional[ET.Element], path: str) -> str:
    if node is None:
        return ""
    found = node.find(path)
    if found is None:
        return ""
    value = found.find("value")
    return ((value.text if value is not None else found.text) or "").strip()


def _num(node: Optional[ET.Element], path: str) -> Optional[float]:
    try:
        return float(_text(node, path).replace(",", ""))
    except ValueError:
        return None


def _flag(node: Optional[ET.Element], path: str) -> bool:
    return _text(node, path).lower() in ("1", "true")


SUFFIXES = ("JR", "JR.", "SR", "SR.", "II", "III", "IV")
ENTITY_WORDS = ("INC", "LLC", "LP", "L.P.", "LTD", "TRUST", "CORP", "CORPORATION", "CO", "FUND", "PARTNERS", "GROUP", "HOLDINGS", "CAPITAL", "MANAGEMENT")


def person_name(raw: str) -> str:
    """SEC lists insiders as "LAST FIRST MIDDLE [JR]" in any case; show "First Middle Last Jr"."""
    parts = raw.replace(",", " ").split()
    if not parts:
        return raw
    entity = any(w.upper().strip(".,") in ENTITY_WORDS for w in parts)
    if len(parts) > 1 and not entity:
        suffix = [w for w in parts[1:] if w.upper() in SUFFIXES]
        rest = [w for w in parts[1:] if w.upper() not in SUFFIXES]
        parts = rest + parts[:1] + suffix
    def cap(w):
        if any(c.islower() for c in w):
            return w
        if w.upper() in ("II", "III", "IV"):
            return w.upper()
        return re.sub(r"[A-Za-z]+", lambda m: m.group(0).capitalize(), w)   # O'BRIEN -> O'Brien, SMITH-JONES -> Smith-Jones
    return " ".join(cap(p) for p in parts)


UNIQUE_TITLE = re.compile(r"chief|\bceo\b|\bcfo\b|\bcoo\b|principal|general counsel", re.I)


def role_of(rel: Optional[ET.Element]) -> Dict[str, Any]:
    """An insider's role from a Form 3/4/5 reporting-owner relationship: officer title, Director, 10% owner or other."""
    officer, director = _flag(rel, "isOfficer"), _flag(rel, "isDirector")
    title = _text(rel, "officerTitle")
    if officer and title:
        role = title
    elif officer:
        role = "Officer"
    elif director:
        role = "Director"
    elif _flag(rel, "isTenPercentOwner"):
        role = "10% owner"
    else:
        role = _text(rel, "otherText") or "Insider"
    if officer and director and "director" not in role.lower():
        role += " & Director"
    return {"role": role, "officer": officer, "director": director, "ten_percent": _flag(rel, "isTenPercentOwner")}


def parse_ownership_xml(xml: str) -> Dict[str, Any]:
    """One Form 3/4/5: the reporting people and their non-derivative (common stock) trades and holdings."""
    root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    owners = []
    for o in root.findall("reportingOwner"):
        owners.append({"cik": _text(o, "reportingOwnerId/rptOwnerCik"), "name": person_name(_text(o, "reportingOwnerId/rptOwnerName")),
                       **role_of(o.find("reportingOwnerRelationship"))})
    plan_flag = _flag(root, "aff10b5One")
    footnotes = " ".join((f.text or "") for f in root.iter("footnote")).lower()
    plan = plan_flag or "10b5-1" in footnotes
    trades, holdings = [], []
    for t in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = _text(t, "transactionCoding/transactionCode")
        shares = _num(t, "transactionAmounts/transactionShares") or 0.0
        price = _num(t, "transactionAmounts/transactionPricePerShare")
        direct = _text(t, "ownershipNature/directOrIndirectOwnership") or "D"
        trades.append({
            "date": _text(t, "transactionDate"), "code": code,
            "label": CODES.get(code, ("Other", "other", "none"))[0], "kind": CODES.get(code, ("", "other", ""))[1],
            "shares": shares, "price": price, "value": shares * price if price else None,
            "acquired": _text(t, "transactionAmounts/transactionAcquiredDisposedCode") == "A",
            "owned_after": _num(t, "postTransactionAmounts/sharesOwnedFollowingTransaction"),
            "direct": direct == "D", "plan_10b5_1": plan if code == "S" or code == "P" else False,
        })
    for h in root.findall("nonDerivativeTable/nonDerivativeHolding"):
        holdings.append({"owned": _num(h, "postTransactionAmounts/sharesOwnedFollowingTransaction"),
                         "direct": (_text(h, "ownershipNature/directOrIndirectOwnership") or "D") == "D"})
    return {"form": _text(root, "documentType"), "period": _text(root, "periodOfReport"), "owners": owners,
            "trades": trades, "holdings": holdings}


def parse_schedule13(xml: str) -> Dict[str, Any]:
    """Holder name, % of the class and event date from an XML Schedule 13D/13G (namespaces vary, so match local names)."""
    def all_of(tag):
        return [m.strip() for m in re.findall(rf"<(?:\w+:)?{tag}>([^<]*)</", xml) if m.strip()]
    names = all_of("reportingPersonName") or all_of("nameOfReportingPerson") or all_of("filerName")
    pcts = all_of("classPercent") or all_of("percentOfClass") or all_of("percentOfClassRepresented")
    shares = all_of("reportingPersonBeneficiallyOwnedAggregateNumberOfShares") or all_of("aggregateAmountOwned") or all_of("aggregateAmountBeneficiallyOwned")
    issuer = (all_of("issuerCik") or all_of("issuerCIK") or [""])[0]
    event = (all_of("eventDateRequiresFilingThisStatement") or all_of("dateOfEvent") or [""])[0]
    pct = None
    for p in pcts:
        try:
            pct = max(pct or 0.0, float(p.replace("%", "").strip()))
        except ValueError:
            pass
    owned = None
    for s in shares:
        try:
            owned = max(owned or 0.0, float(s.replace(",", "")))
        except ValueError:
            pass
    return {"holder": names[0] if names else "", "percent": pct, "shares": owned, "event_date": event, "issuer_cik": issuer}


def _recent(sub: Dict[str, Any], forms, since: str) -> List[Dict[str, Any]]:
    r = (sub.get("filings") or {}).get("recent") or {}
    out = []
    for i, form in enumerate(r.get("form") or []):
        if form in forms and (r["filingDate"][i] or "") >= since:
            out.append({"form": form, "filed": r["filingDate"][i], "accession": r["accessionNumber"][i], "document": r["primaryDocument"][i]})
    return out


def _doc_url(cik: str, f: Dict[str, Any]) -> str:
    # primaryDocument points at SEC's rendered view ("xslF345X06/form4.xml"); the raw XML sits beside the folder
    return f"{ARCHIVES}/{int(cik)}/{f['accession'].replace('-', '')}/{f['document'].split('/')[-1]}"


def _index_url(cik: str, f: Dict[str, Any]) -> str:
    return f"{ARCHIVES}/{int(cik)}/{f['accession'].replace('-', '')}/{f['accession']}-index.htm"


def insider_report(client, cik: str, price: Optional[float] = None, today: Optional[date] = None) -> Dict[str, Any]:
    """Roster, trades over the last year, a plain summary, and 5%+ holders, from the company's SEC filings."""
    today = today or date.today()
    sub = client.submissions(cik)
    roster_since = (today - timedelta(days=ROSTER_DAYS)).isoformat()
    trade_since = (today - timedelta(days=TRADE_DAYS)).isoformat()
    filings = _recent(sub, INSIDER_FORMS, roster_since)
    capped = len(filings) > MAX_INSIDER_FILINGS
    filings = filings[:MAX_INSIDER_FILINGS]   # newest first

    def load(f):
        try:
            return f, parse_ownership_xml(client.get_text(_doc_url(cik, f)))
        except Exception:
            return f, None
    with ThreadPoolExecutor(max_workers=4) as pool:   # SecClient spaces the requests; threads only overlap the waiting
        parsed = list(pool.map(load, filings))

    people: Dict[str, Dict[str, Any]] = {}
    trades: List[Dict[str, Any]] = []
    for f, doc in parsed:   # newest first, so the first time a person appears is their latest filing
        if not doc or not doc["owners"]:
            continue
        lead = doc["owners"][0]
        key = lead["cik"] or lead["name"]
        p = people.get(key)
        if p is None:
            direct = [t["owned_after"] for t in doc["trades"] if t["direct"] and t["owned_after"] is not None]
            direct += [h["owned"] for h in doc["holdings"] if h["direct"] and h["owned"] is not None]
            p = people[key] = {**lead, "last_filed": f["filed"], "shares": direct[-1] if direct else None, "filing_url": _index_url(cik, f)}
        if f["filed"] >= trade_since:
            for t in doc["trades"]:
                if t["date"] >= trade_since:
                    trades.append({**t, "name": lead["name"], "role": p["role"], "filed": f["filed"], "url": _index_url(cik, f)})

    # When a newer filer holds the same one-person title (CFO, principal accounting officer...), the older one has left.
    current, taken = [], set()
    for p in people.values():   # insertion order = newest filing first
        title = p["role"].replace(" & Director", "").strip().lower()
        if p["officer"] and UNIQUE_TITLE.search(title):
            if title in taken:
                continue
            taken.add(title)
        current.append(p)
    roster = sorted(current, key=lambda p: (
        0 if re.search(r"\bchief executive|\bceo\b", p["role"], re.I) else 1 if p["officer"] else 2 if p["director"] else 3, p["name"]))
    for p in roster:
        p["value"] = p["shares"] * price if p["shares"] is not None and price else None
    trades.sort(key=lambda t: t["date"], reverse=True)

    def total(kind, field="value"):
        return sum(t[field] or 0 for t in trades if t["kind"] == kind)
    buys = [t for t in trades if t["kind"] == "buy"]
    sells = [t for t in trades if t["kind"] == "sell"]
    planned = [t for t in sells if t["plan_10b5_1"]]
    months: Dict[str, Dict[str, float]] = {}
    for i in range(11, -1, -1):
        mm = today.month - i
        m = f"{today.year + (mm - 1) // 12}-{(mm - 1) % 12 + 1:02d}"
        months[m] = {"month": m, "bought": 0.0, "sold": 0.0}
    for t in buys + sells:
        m = months.get(t["date"][:7])
        if m and t["value"]:
            m["bought" if t["kind"] == "buy" else "sold"] += t["value"]

    holders = major_holders(client, cik, sub, today)
    return {
        "roster": roster, "trades": trades, "holders": holders, "monthly": list(months.values()),
        "summary": {
            "buy_count": len(buys), "buy_value": total("buy"), "buyers": len({t["name"] for t in buys}),
            "sell_count": len(sells), "sell_value": total("sell"), "sellers": len({t["name"] for t in sells}),
            "planned_sell_share": (len(planned) / len(sells)) if sells else None,
            "net_value": total("buy") - total("sell"),
            "tax_count": sum(1 for t in trades if t["kind"] == "tax"), "award_count": sum(1 for t in trades if t["kind"] == "award"),
            "window_days": TRADE_DAYS, "filings_read": len(filings), "capped": capped,
        },
        "company": sub.get("name"), "sic": sub.get("sic"), "industry": sub.get("sicDescription"),
    }


def major_holders(client, cik: str, sub: Dict[str, Any], today: date) -> List[Dict[str, Any]]:
    """Latest Schedule 13D/13G per holder (XML era), dropping holders who reported falling to zero."""
    since = (today - timedelta(days=3 * 365)).isoformat()
    latest: Dict[str, Dict[str, Any]] = {}
    for f in _recent(sub, HOLDER_FORMS, since)[:25]:
        try:
            info = parse_schedule13(client.get_text(_doc_url(cik, f)))
        except Exception:
            continue
        name = info["holder"]
        # a company's filing list also holds the 13Gs it filed about stakes it owns in others
        if info["issuer_cik"] and int(info["issuer_cik"]) != int(cik):
            continue
        if not name or name.lower() in latest:
            continue
        latest[name.lower()] = {**info, "holder": name, "form": f["form"], "filed": f["filed"], "url": _index_url(cik, f),
                                "type": "Active (13D)" if "13D" in f["form"] else "Passive (13G)"}
    return sorted((h for h in latest.values() if (h["percent"] or 0) > 0), key=lambda h: -(h["percent"] or 0))
