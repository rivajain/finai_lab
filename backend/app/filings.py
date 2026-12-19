"""Automatic SEC EDGAR filing retrieval for the research agent.

For a ticker, picks the latest annual report (10-K, or 20-F / 40-F for foreign filers),
the latest 10-Q if it is newer than that annual report, the latest earnings release
(8-K Item 2.02, using its EX-99 press-release exhibit) and the latest proxy statement
(DEF 14A, which covers the board, governance and executive pay), downloads them and
turns their HTML into plain text for indexing.

Selection and HTML parsing are pure functions; SecClient does the network calls and
keeps under SEC's fair-access limit of 10 requests a second.
"""
from __future__ import annotations

import re
import threading
import time
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional

import requests

SEC_ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
SEC_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik}.json"
ANNUAL_FORMS = ("10-K", "20-F", "40-F")
MAX_TEXT_CHARS = 1_500_000  # a long proxy statement is ~600k characters of text

LABELS = {
    "10-K": "Annual report (10-K)",
    "20-F": "Annual report (20-F)",
    "40-F": "Annual report (40-F)",
    "10-Q": "Quarterly report (10-Q)",
    "8-K": "Earnings release (8-K)",
    "DEF 14A": "Proxy statement (DEF 14A)",
}


# ---------------------------------------------------------------- HTML to text


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "br", "tr", "li", "table", "section", "h1", "h2", "h3", "h4", "h5", "h6"}
    # ix:header holds hidden inline-XBRL facts; the rest is never readable text.
    SKIP = {"script", "style", "head", "title", "ix:header"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.skipping = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self.SKIP:
            self.skipping += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    """Readable text from a filing's HTML: hidden XBRL, scripts and styles removed, whitespace tidied."""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts).replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"(\s*\|\s*)+\n", "\n", text)  # rows of empty table cells
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


# ---------------------------------------------------------------- selection


def select_filings(submissions: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The filings worth reading, newest of each kind, from an EDGAR submissions document."""
    recent = (submissions.get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    rows = [
        {
            "form": forms[i],
            "accession": recent["accessionNumber"][i],
            "filing_date": recent["filingDate"][i],
            "report_date": (recent.get("reportDate") or [""] * len(forms))[i] or None,
            "primary_document": recent["primaryDocument"][i],
            "items": (recent.get("items") or [""] * len(forms))[i] or "",
        }
        for i in range(len(forms))
    ]
    rows.sort(key=lambda r: r["filing_date"], reverse=True)

    def newest(match) -> Optional[Dict[str, Any]]:
        return next((r for r in rows if match(r)), None)

    chosen: List[Dict[str, Any]] = []
    annual = newest(lambda r: r["form"] in ANNUAL_FORMS)
    if annual:
        chosen.append(annual)
    quarterly = newest(lambda r: r["form"] == "10-Q")
    # A 10-Q older than the annual report is already superseded by it.
    if quarterly and (not annual or quarterly["filing_date"] > annual["filing_date"]):
        chosen.append(quarterly)
    earnings = newest(lambda r: r["form"] == "8-K" and "2.02" in r["items"].split(","))
    if earnings:
        chosen.append(earnings)
    proxy = newest(lambda r: r["form"] == "DEF 14A")
    if proxy:
        chosen.append(proxy)
    for row in chosen:
        row["label"] = LABELS.get(row["form"], row["form"])
    return chosen


def earnings_exhibit(index: Dict[str, Any]) -> Optional[str]:
    """The press-release exhibit (EX-99.x) in a filing's index.json, if any."""
    names = [item.get("name", "") for item in (index.get("directory") or {}).get("item", [])]
    for name in names:
        if re.search(r"ex-?99", name, re.IGNORECASE) and name.lower().endswith((".htm", ".html", ".txt")):
            return name
    return None


def filing_url(cik: str, accession: str, document: str) -> str:
    return f"{SEC_ARCHIVES}/{int(cik)}/{accession.replace('-', '')}/{document}"


# ---------------------------------------------------------------- network


class SecClient:
    """Rate-limited EDGAR client. SEC asks for a User-Agent naming the app and a contact."""

    def __init__(self, user_agent: str, min_interval: float = 0.12) -> None:
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"})
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._last = 0.0

    def _get(self, url: str) -> requests.Response:
        """GET with a minimum gap between requests (SEC's fair-access limit is 10 a second); raises on HTTP errors."""
        with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
        response = self.session.get(url, timeout=30)
        response.raise_for_status()
        return response

    def get_json(self, url: str) -> Dict[str, Any]:
        return self._get(url).json()

    def get_text(self, url: str) -> str:
        return self._get(url).text

    def submissions(self, cik: str) -> Dict[str, Any]:
        return self.get_json(SEC_SUBMISSIONS.format(cik=str(cik).zfill(10)))

    def filing_text(self, cik: str, filing: Dict[str, Any]) -> Dict[str, Any]:
        """Download one selected filing; for an earnings 8-K, prefer its press-release exhibit."""
        document = filing["primary_document"]
        if filing["form"] == "8-K":
            try:
                index = self.get_json(f"{SEC_ARCHIVES}/{int(cik)}/{filing['accession'].replace('-', '')}/index.json")
                document = earnings_exhibit(index) or document
            except requests.RequestException:
                pass
        url = filing_url(cik, filing["accession"], document)
        raw = self.get_text(url)
        text = html_to_text(raw) if document.lower().endswith((".htm", ".html")) else raw
        return {"url": url, "document": document, "text": text[:MAX_TEXT_CHARS], "truncated": len(text) > MAX_TEXT_CHARS}
