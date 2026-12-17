from datetime import date

import pytest

from app import ownership, payouts

FORM4 = """<?xml version="1.0"?>
<ownershipDocument>
  <documentType>4</documentType><periodOfReport>2026-12-08</periodOfReport>
  <reportingOwner>
    <reportingOwnerId><rptOwnerCik>0001</rptOwnerCik><rptOwnerName>O'BRIEN DEIRDRE JR</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>1</isOfficer><officerTitle>Chief Executive Officer</officerTitle></reportingOwnerRelationship>
  </reportingOwner>
  <aff10b5One>true</aff10b5One>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-08</value></transactionDate>
      <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
      <transactionAmounts><transactionShares><value>1,000</value></transactionShares><transactionPricePerShare><value>50</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode></transactionAmounts>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>9000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
    </nonDerivativeTransaction>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-01</value></transactionDate>
      <transactionCoding><transactionCode>F</transactionCode></transactionCoding>
      <transactionAmounts><transactionShares><value>200</value></transactionShares><transactionPricePerShare><value>49</value></transactionPricePerShare></transactionAmounts>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>10000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>"""


def test_parse_form4():
    doc = ownership.parse_ownership_xml(FORM4)
    owner = doc["owners"][0]
    assert owner["name"] == "Deirdre O'Brien Jr" and owner["role"] == "Chief Executive Officer & Director"
    sale, tax = doc["trades"]
    assert (sale["label"], sale["kind"], sale["shares"], sale["value"], sale["plan_10b5_1"]) == ("Open-market sale", "sell", 1000, 50000, True)
    assert tax["kind"] == "tax" and tax["plan_10b5_1"] is False   # the plan flag only describes buys and sells


@pytest.mark.parametrize("raw,shown", [("COOK TIMOTHY D", "Timothy D Cook"), ("ROBERTSON DONALD F JR", "Donald F Robertson Jr"),
                                       ("Kress Colette", "Colette Kress"), ("BERKSHIRE HATHAWAY INC", "Berkshire Hathaway Inc")])
def test_person_name(raw, shown):
    assert ownership.person_name(raw) == shown


def test_schedule13_ignores_stakes_the_company_owns_elsewhere():
    xml = "<a><issuerCik>0000999</issuerCik><reportingPersonName>Vanguard</reportingPersonName><classPercent>7.5</classPercent></a>"
    info = ownership.parse_schedule13(xml)
    assert info == {"holder": "Vanguard", "percent": 7.5, "shares": None, "event_date": "", "issuer_cik": "0000999"}

    class Client:
        def get_text(self, url):
            return xml
    sub = {"filings": {"recent": {"form": ["SCHEDULE 13G"], "filingDate": ["2026-05-01"], "accessionNumber": ["0001-26-1"], "primaryDocument": ["x/primary_doc.xml"]}}}
    assert ownership.major_holders(Client(), "999", sub, date(2026, 12, 1))[0]["holder"] == "Vanguard"
    assert ownership.major_holders(Client(), "123", sub, date(2026, 12, 1)) == []   # filed BY company 123 about another issuer


def test_insider_report_roster_and_summary():
    class Client:
        def submissions(self, cik):
            return {"name": "Co", "filings": {"recent": {"form": ["4", "4"], "filingDate": ["2026-12-09", "2025-01-02"],
                    "accessionNumber": ["a-1", "b-2"], "primaryDocument": ["x/new.xml", "x/old.xml"]}}}
        def get_text(self, url):
            if url.endswith("old.xml"):   # an earlier CEO: same unique title, older filing, so not current
                return FORM4.replace("O'BRIEN DEIRDRE JR", "SMITH JOHN").replace("0001<", "0002<")
            return FORM4
    r = ownership.insider_report(Client(), "5", price=60.0, today=date(2026, 12, 17))
    assert [p["name"] for p in r["roster"]] == ["Deirdre O'Brien Jr"]
    assert r["roster"][0]["shares"] == 10000 and r["roster"][0]["value"] == 600000   # latest direct holding in the filing
    s = r["summary"]
    assert (s["sell_count"], s["sell_value"], s["buy_count"], s["planned_sell_share"], s["tax_count"]) == (1, 50000, 0, 1.0, 1)
    assert len(r["monthly"]) == 12 and r["monthly"][-1] == {"month": "2026-12", "bought": 0.0, "sold": 50000}


def test_sector_fund():
    assert payouts.sector_fund("3571") == "XLK" and payouts.sector_fund(2834) == "XLV" and payouts.sector_fund("6022") == "XLF"
    assert payouts.sector_fund("6798") == "XLRE" and payouts.sector_fund(None) is None


def test_dividend_profile():
    events = [(date(y, m, 15), 0.25 * 1.05 ** (y - 2015)) for y in range(2015, 2027) for m in (3, 6, 9, 12) if date(y, m, 15) < date(2026, 12, 17)]
    p = payouts.dividend_profile(events, 50.0, date(2026, 12, 17), [10.0], [20.0], [12.5], [5.0], ["FY2026"], 500.0, 0.012, 0.02)
    assert p["pays_dividend"] and p["frequency"] == 4
    assert p["growth"]["5y"] == pytest.approx(0.05) and p["streak_years"] == 10 and p["streak_at_least"] and p["cuts"] == []
    assert p["payout_ratio"] == 0.5 and p["cash_payout_ratio"] == 0.8 and p["shareholder_yield"] == pytest.approx(0.03)
    assert p["yield"] == pytest.approx(sum(a for d, a in events if d.year == 2026 or d >= date(2025, 12, 18)) / 50)
    assert [c["ok"] for c in p["checks"]] == [True, True, True, True, True]
    cut = payouts.dividend_profile([(date(2023, 6, 1), 1.0), (date(2024, 6, 1), 0.5), (date(2025, 6, 1), 0.5)], 10.0, date(2025, 12, 1),
                                   [None], [None], [None], [None], ["FY2025"], None, None, None)
    assert cut["cuts"] == [2024] and cut["streak_years"] == 0


def test_non_payer():
    p = payouts.dividend_profile([], 100.0, date(2026, 12, 1), [None], [5.0], [5.0], [3.0], ["FY2026"], 1000.0, 0.012, None)
    assert not p["pays_dividend"] and p["checks"] == [] and p["shareholder_yield"] == pytest.approx(0.003)
