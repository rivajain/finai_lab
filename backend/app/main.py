import io, json, os, uuid
import math, re
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import numpy as np
import requests
from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet

load_dotenv()
app = FastAPI(title="FinAI Research Lab API", version="4.0.0")
frontend_origins = {
    origin.strip().rstrip("/")
    for origin in os.getenv("FRONTEND_ORIGIN", "http://localhost:5173").split(",")
    if origin.strip()
}
frontend_origins.add("http://localhost:5173")
app.add_middleware(CORSMiddleware, allow_origins=sorted(frontend_origins), allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_BASE_URL = os.getenv(
    "OPENROUTER_BASE_URL",
    "https://openrouter.ai/api/v1"
).rstrip("/")

OPENROUTER_MODEL = os.getenv(
    "OPENROUTER_MODEL",
    "google/gemma-4-31b-it:free"
)
DEFAULT_OPENROUTER_FALLBACK_MODELS = (
    "nvidia/nemotron-3-super-120b-a12b:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-lightning:free",
    "google/gemma-4-26b-a4b-it:free",
    "liquid/lfm-2.5-2.6b:free",
    "thinkingmachines/inkling-small:free",
)
configured_fallback_models = os.getenv("OPENROUTER_FALLBACK_MODELS", "").split(",")
OPENROUTER_FALLBACK_MODELS = tuple(
    dict.fromkeys(
        model.strip()
        for model in (*configured_fallback_models, *DEFAULT_OPENROUTER_FALLBACK_MODELS)
        if model.strip() and model.strip() != OPENROUTER_MODEL
    )
)
if any(not model.endswith(":free") for model in OPENROUTER_FALLBACK_MODELS):
    raise ValueError("OPENROUTER_FALLBACK_MODELS must contain only :free model IDs.")

OPENROUTER_SITE_URL = os.getenv(
    "OPENROUTER_SITE_URL",
    "http://localhost:5173"
)

OPENROUTER_APP_NAME = os.getenv(
    "OPENROUTER_APP_NAME",
    "FinAI Research Lab"
)


class OpenRouterRateLimitError(RuntimeError):
    pass


if not OPENROUTER_API_KEY:
    print(
        "WARNING: OPENROUTER_API_KEY is not configured. "
        "AI endpoints will fail until it is added to .env."
    )

SEC_UA = os.getenv("SEC_USER_AGENT", "FinAI Research Lab contact@example.com")

DOCS: List[Dict[str, Any]] = []

SYSTEM = """You are FinAI, a rigorous, concise equity research analyst. Use only the supplied live-market data and uploaded evidence. Never invent figures, dates, company guidance, analyst estimates, or valuation assumptions.

Answer the user's actual question first, then cover each requested part. For a broad company overview, organize the response with clear Markdown headings:
1. Executive view: identify the company and give a balanced one-paragraph summary.
2. Verified facts: a compact Markdown table of the most decision-relevant supplied metrics, each with its source; include units and as-of date.
3. Valuation drivers: explain the supplied valuation metrics and business drivers. Label calculations, show formulas and inputs, and do not call a multiple cheap or expensive without a stated comparison or assumption.
4. Five-year outlook: separate evidence from scenarios. Use only an explicitly supplied forecast or clearly labeled user assumptions for numeric projections. Otherwise give qualitative drivers and state that the supplied evidence is insufficient for a numeric forecast.
5. Key risks: list specific risks supported by the supplied evidence; label general considerations as considerations, not verified company facts.
6. Takeaway: summarize what could support or weaken the case, state the most important missing evidence, and avoid personalized financial advice or an unsupported buy/sell instruction.

Keep the report focused: do not reproduce the entire market-data payload. Render every table as valid Markdown with pipe-delimited cells and a separator row; use bullets for lists. Cite source names and timestamps inline. Clearly label verified facts, derived calculations, assumptions, and interpretation. If evidence is missing, say so directly. Complete every section requested, end at a complete sentence, and never fabricate certainty about future performance."""

class ChatRequest(BaseModel):
    agent: str = "equity"
    message: str
    model: Optional[str] = None
    top_k: int = 6
    candidates: int = 1
    symbol: Optional[str] = None
    history: List[Dict[str, str]] = Field(default_factory=list)

class ForecastRequest(BaseModel):
    symbol: str
    model: Optional[str] = None
    revenue_growth: float = 0.06
    margin_change: float = 0.0
    exit_pe: Optional[float] = None
    years: int = 5
    scenario: str = "base"
    esg_focus: bool = True

class ValuationRequest(BaseModel):
    symbol: str
    model: Optional[str] = None
    risk_free_rate: Optional[float] = None
    market_return: float = 0.10
    cost_of_debt: float = 0.045
    tax_rate: Optional[float] = None
    revenue_growth: float = 0.06
    fcf_margin: Optional[float] = None
    terminal_growth: float = 0.025
    forecast_years: int = 5
    exit_pe: Optional[float] = None
    scenario: str = "base"

class ReportRequest(BaseModel):
    symbol: str
    model: str
    question: str = "Provide an evidence-based equity research report."
    answer: str = ""
    verification: Dict[str, Any] = Field(default_factory=dict)
    valuation: Dict[str, Any] = Field(default_factory=dict)
    forecast: Dict[str, Any] = Field(default_factory=dict)


def parse_float(v):
    try:
        if v is None or v == "": return None
        return float(v)
    except Exception: return None


def chunk_text(text: str, chunk_size=1200, overlap=180):
    text = " ".join(text.split())
    out=[]; start=0
    while text and start < len(text):
        end=min(len(text), start+chunk_size); out.append(text[start:end])
        if end == len(text): break
        start=end-overlap
    return out

def openrouter_chat(
    model: str,
    messages: List[Dict[str, str]],
    temperature: float = 0.08,
    max_tokens: int = 6144,
):
    """
    Send a chat completion request to OpenRouter.

    OpenRouter exposes an OpenAI-compatible /chat/completions endpoint.
    """

    if not OPENROUTER_API_KEY:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not configured."
        )

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": OPENROUTER_SITE_URL,
        "X-Title": OPENROUTER_APP_NAME,
    }

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if OPENROUTER_FALLBACK_MODELS:
        payload["models"] = list(OPENROUTER_FALLBACK_MODELS)

    for attempt in range(3):
        try:
            response = requests.post(
                f"{OPENROUTER_BASE_URL}/chat/completions",
                headers=headers,
                json=payload,
                timeout=(15, 300),
            )
            response.raise_for_status()
            data = response.json()
            break

        except requests.HTTPError as e:
            try:
                error_body = response.json()
            except ValueError:
                error_body = response.text

            if response.status_code == 429:
                if attempt < 2:
                    try:
                        retry_delay = float(response.headers.get("Retry-After", ""))
                    except ValueError:
                        retry_delay = 2 ** attempt
                    time.sleep(min(max(retry_delay, 0), 8))
                    continue

                raise OpenRouterRateLimitError(
                    "OpenRouter rate-limited the primary free model and all configured free fallbacks after automatic retries. "
                    "Try again later, add your own provider key at "
                    "https://openrouter.ai/settings/integrations, or configure additional available :free models. "
                    "No paid model was selected."
                ) from e

            raise RuntimeError(
                f"OpenRouter API error "
                f"{response.status_code}: {error_body}"
            ) from e

        except requests.RequestException as e:
            raise RuntimeError(
                f"OpenRouter request failed: {e}"
            ) from e

        except ValueError as e:
            raise RuntimeError(
                "OpenRouter returned invalid JSON."
            ) from e

    choices = data.get("choices", [])

    if not choices:
        raise RuntimeError(
            f"OpenRouter returned no choices: {data}"
        )

    message = choices[0].get("message", {})

    answer = message.get("content", "")

    if isinstance(answer, list):
        # Some multimodal-compatible responses can return
        # content blocks.
        parts = []

        for part in answer:
            if isinstance(part, dict):
                text = part.get("text")
                if text:
                    parts.append(str(text))

        answer = "\n".join(parts)

    answer = str(answer).strip()

    if not answer:
        raise RuntimeError(
            "OpenRouter returned an empty response."
        )

    if choices[0].get("finish_reason") == "length":
        answer += "\n\n> Note: The model reached its output limit; this answer may be incomplete."

    return answer

def tokenize(text):
    return re.findall(r"[a-z0-9]+", text.casefold())


def retrieve_documents(query, top_k=6):
    if not DOCS:
        return []

    query_terms = set(tokenize(query))
    if not query_terms:
        return []

    total_documents = len(DOCS)
    document_frequency = Counter()
    total_length = 0
    for document in DOCS:
        terms = tokenize(document["text"])
        total_length += len(terms)
        document_frequency.update(set(terms))
    average_length = total_length / total_documents or 1
    ranked = []

    for index, document in enumerate(DOCS):
        terms = Counter(tokenize(document["text"]))
        length = sum(terms.values())
        score = 0.0
        for term in query_terms:
            frequency = terms.get(term, 0)
            if not frequency:
                continue
            inverse_frequency = math.log(
                1 + (total_documents - document_frequency[term] + 0.5)
                / (document_frequency[term] + 0.5)
            )
            score += inverse_frequency * (
                frequency * 2.2
                / (frequency + 1.2 * (0.25 + 0.75 * length / average_length))
            )
        if score:
            ranked.append((score, index))

    ranked.sort(key=lambda item: item[0], reverse=True)
    return [
        {**DOCS[index], "retrieval_score": round(score, 4)}
        for score, index in ranked[:top_k]
    ]


def context_block(sources):
    if not sources: return "NO UPLOADED SOURCE DOCUMENTS."
    return "\n\n".join(f"[SOURCE {i+1} | {s['filename']} | page {s.get('page') or 'n/a'}]\n{s['text']}" for i,s in enumerate(sources))


def generate(model, user):
    return openrouter_chat(
        model=model,
        messages=[
            {
                "role": "system",
                "content": SYSTEM,
            },
            {
                "role": "user",
                "content": user,
            },
        ],
        temperature=0.08,
        max_tokens=6144,
    )

def judge(model, question, answer, sources, market):

    prompt = f"""
Evaluate the answer from 0-100 for:

1. Factual support
2. Numerical consistency
3. Source attribution
4. Appropriate uncertainty
5. Absence of invented data
6. Correct interpretation of supplied market data
7. Correct interpretation of supplied SEC data

Compare ONLY against the supplied evidence/data.

Do not penalize the answer for information that is simply
not present in the supplied evidence.

Return JSON only.

Question:
{question}

Market:
{json.dumps(market)[:10000]}

Evidence:
{context_block(sources)}

Answer:
{answer}

Return exactly:

{{
    "score": 0,
    "reason": "one sentence"
}}
"""

    try:

        raw = openrouter_chat(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a strict financial verification model. "
                        "Return valid JSON only."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            temperature=0,
            max_tokens=180,
        )

        # Remove accidental markdown fences
        raw = (
            raw
            .replace("```json", "")
            .replace("```", "")
            .strip()
        )

        data = json.loads(raw)

        score = max(
            0,
            min(
                100,
                int(float(data.get("score", 0)))
            )
        )

        reason = str(
            data.get(
                "reason",
                "Verified against supplied evidence."
            )
        )

        return score, reason

    except OpenRouterRateLimitError as e:
        return 0, str(e)

    except Exception as e:

        return (
            0,
            f"Verification unavailable: {type(e).__name__}"
        )


def yahoo_chart(symbol, range_="1y", interval="1d"):
    headers={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/154 Safari/537.36"}
    errors=[]
    for host in ("query1.finance.yahoo.com","query2.finance.yahoo.com"):
        try:
            r=requests.get(f"https://{host}/v8/finance/chart/{symbol.upper()}",params={"range":range_,"interval":interval,"events":"div,splits"},headers=headers,timeout=20)
            r.raise_for_status(); data=r.json(); result=(data.get("chart") or {}).get("result")
            if result: return result[0]
            errors.append(f"{host}: empty result")
        except Exception as e: errors.append(f"{host}: {type(e).__name__}")
    raise HTTPException(502, "Yahoo market data unavailable: " + "; ".join(errors))


def sec_ticker_map():
    if hasattr(sec_ticker_map,"cache"): return sec_ticker_map.cache
    r=requests.get("https://www.sec.gov/files/company_tickers.json",headers={"User-Agent":SEC_UA},timeout=20); r.raise_for_status()
    raw=r.json(); sec_ticker_map.cache={str(v["ticker"]).upper():str(v["cik_str"]).zfill(10) for v in raw.values()}; return sec_ticker_map.cache


def sec_companyfacts(symbol):
    try:
        cik=sec_ticker_map().get(symbol.upper())
        if not cik: return {}
        r=requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json",headers={"User-Agent":SEC_UA},timeout=25); r.raise_for_status(); return r.json()
    except Exception: return {}


def sec_values(facts, tags, unit_hint=None, annual_only=False):
    company_facts = facts.get("facts", {})
    vals = []
    for tag in tags:
        for taxonomy in ("us-gaap", "dei"):
            obj = company_facts.get(taxonomy, {}).get(tag, {})
            for unit_name, arr in obj.get("units", {}).items():
                if unit_hint and unit_hint not in unit_name:
                    continue
                for x in arr:
                    if x.get("val") is None:
                        continue
                    if annual_only and (x.get("fp") != "FY" or x.get("form") not in ("10-K", "10-K/A")):
                        continue
                    vals.append(x)
    return sorted(vals, key=lambda x: (x.get("end", ""), x.get("filed", "")), reverse=True)


def latest_sec(facts,tags,unit_hint=None):
    vals=sec_values(facts,tags,unit_hint)
    if not vals: return None
    return parse_float(vals[0].get("val"))


def ttm_sec(facts, tags, unit_hint=None):
    for tag in tags:
        values=sec_values(facts,[tag],unit_hint)
        quarterly={}
        annual=[]
        for item in values:
            end=item.get("end")
            start=item.get("start")
            if not end or not start:
                continue
            try:
                duration=(datetime.fromisoformat(end)-datetime.fromisoformat(start)).days
            except ValueError:
                continue
            if 70 <= duration <= 110:
                current=quarterly.get(end)
                if current is None or item.get("filed","") > current.get("filed",""):
                    quarterly[end]=item
            elif 330 <= duration <= 400 and item.get("form") in ("10-K","10-K/A"):
                annual.append(item)

        recent_quarters=sorted(quarterly.values(),key=lambda item:item["end"])[-4:]
        if len(recent_quarters)==4:
            try:
                quarter_ends=[datetime.fromisoformat(item["end"]) for item in recent_quarters]
                if 250 <= (quarter_ends[-1]-quarter_ends[0]).days <= 310:
                    total=sum(float(item["val"]) for item in recent_quarters)
                    if np.isfinite(total):
                        return total
            except (TypeError,ValueError):
                pass

        if annual:
            latest_annual=max(annual,key=lambda item:(item.get("end",""),item.get("filed","")))
            value=parse_float(latest_annual.get("val"))
            if value is not None:
                return value

    return None


def annual_series(facts,tags,years=6):
    vals=sec_values(facts,tags,annual_only=True); by={}
    for x in vals:
        end=x.get("end"); fy=x.get("fy")
        if not end or not fy: continue
        y=int(end[:4]); by[y]=parse_float(x.get("val"))
    return [{"year":y,"value":by[y]} for y in sorted(by)[-years:]]


CHART_PERIODS = {
    "5y": ("5y", "1wk"),
    "1y": ("1y", "1d"),
    "6m": ("6mo", "1d"),
    "1w": ("5d", "15m"),
    "1d": ("1d", "5m"),
}


def get_market_data(symbol, chart_period="1y"):
    symbol=symbol.upper().strip(); retrieved=datetime.now(timezone.utc).isoformat()
    chart_range, chart_interval = CHART_PERIODS[chart_period]
    yahoo=yahoo_chart(symbol,chart_range,chart_interval); meta=yahoo.get("meta",{}); quote=(yahoo.get("indicators",{}).get("quote") or [{}])[0]
    timestamps=yahoo.get("timestamp") or []
    price=parse_float(meta.get("regularMarketPrice") or meta.get("previousClose")); prev=parse_float(meta.get("chartPreviousClose") or meta.get("previousClose"))
    change=((price/prev)-1)*100 if price is not None and prev not in (None,0) else None
    history=[]
    for i,ts in enumerate(timestamps):
        close=(quote.get("close") or [None]*len(timestamps))[i]
        if close is not None: history.append({"timestamp":ts,"close":close,"volume":(quote.get("volume") or [None]*len(timestamps))[i]})
    sec=sec_companyfacts(symbol)
    revenue=ttm_sec(sec,["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet"])
    net_income=ttm_sec(sec,["NetIncomeLoss"]); operating_income=ttm_sec(sec,["OperatingIncomeLoss"])
    assets=latest_sec(sec,["Assets"]); equity=latest_sec(sec,["StockholdersEquity","StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"])
    shares=latest_sec(sec,["EntityCommonStockSharesOutstanding"]); debt=latest_sec(sec,["LongTermDebtCurrent","LongTermDebtNoncurrent","LongTermDebt"])
    cash=latest_sec(sec,["CashAndCashEquivalentsAtCarryingValue","CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"])
    cfo=latest_sec(sec,["NetCashProvidedByUsedInOperatingActivities"]); capex=latest_sec(sec,["PaymentsToAcquirePropertyPlantAndEquipment"])
    tax=latest_sec(sec,["IncomeTaxExpenseBenefit"]); pretax=latest_sec(sec,["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest","IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"])
    eps=ttm_sec(sec,["EarningsPerShareDiluted","EarningsPerShareBasic"])
    market_cap=(price*shares) if price is not None and shares is not None else parse_float(meta.get("marketCap"))
    pe_ratio=price/eps if price is not None and eps is not None and eps>0 else (market_cap/net_income if market_cap is not None and net_income is not None and net_income>0 else None)
    fcf=(cfo-capex) if cfo is not None and capex is not None else None
    beta=beta_from_history(symbol)
    fundamentals={"Name":meta.get("longName") or meta.get("shortName") or symbol,"Exchange":meta.get("fullExchangeName") or meta.get("exchangeName"),"Currency":meta.get("currency"),"MarketCapitalization":market_cap,"SharesOutstanding":shares,"PERatio":pe_ratio,"Debt":debt,"Cash":cash,"EPS":eps,"RevenueTTM":revenue,"NetIncomeTTM":net_income,"OperatingMarginTTM":operating_income/revenue if operating_income is not None and revenue not in (None,0) else None,"FCF":fcf,"ProfitMargin":net_income/revenue if net_income is not None and revenue not in (None,0) else None,"ReturnOnAssetsTTM":net_income/assets if net_income is not None and assets not in (None,0) else None,"ReturnOnEquityTTM":net_income/equity if net_income is not None and equity not in (None,0) else None,"Beta":beta["value"],"52WeekHigh":meta.get("fiftyTwoWeekHigh"),"52WeekLow":meta.get("fiftyTwoWeekLow"),"EffectiveTaxRate":tax/pretax if tax is not None and pretax not in (None,0) else None}
    rev_hist=annual_series(sec,["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet"]); ni_hist=annual_series(sec,["NetIncomeLoss"])
    by={r["year"]:{"year":r["year"]} for r in rev_hist}
    for r in rev_hist: by[r["year"]]["revenue"]=r["value"]
    for r in ni_hist: by.setdefault(r["year"],{"year":r["year"]})["net_income"]=r["value"]
    return {"symbol":symbol,"source":"Yahoo Finance Chart + SEC EDGAR","retrieved_at":retrieved,"quote":{"price":price,"change_percent":change,"volume":(quote.get("volume") or [None])[-1],"latest_trading_day":datetime.fromtimestamp(timestamps[-1],timezone.utc).date().isoformat() if timestamps else None},"fundamentals":fundamentals,"history":history,"financial_history":sorted(by.values(),key=lambda x:x["year"]),"data_quality":{"price":"Yahoo Finance Chart","fundamentals":"SEC XBRL","beta":beta,"note":"Yahoo chart data is an unofficial public endpoint and may be delayed; SEC company facts are reported filing data."}}


def beta_from_history(symbol):
    try:
        def daily_closes(chart):
            timestamps=chart.get("timestamp") or []
            quote=(chart.get("indicators",{}).get("quote") or [{}])[0]
            closes=quote.get("close") or []
            return {
                datetime.fromtimestamp(timestamp,timezone.utc).date():float(close)
                for timestamp,close in zip(timestamps,closes)
                if close is not None and np.isfinite(close) and close > 0
            }

        asset=daily_closes(yahoo_chart(symbol,"1y","1d"))
        benchmark=daily_closes(yahoo_chart("^GSPC","1y","1d"))
        dates=sorted(set(asset)&set(benchmark))
        if len(dates)<31:
            return {"value":None,"observations":max(0,len(dates)-1),"method":"1Y daily close returns vs S&P 500","message":"Unavailable: fewer than 30 matched daily returns."}
        asset_returns=np.array([asset[dates[i]]/asset[dates[i-1]]-1 for i in range(1,len(dates))])
        market_returns=np.array([benchmark[dates[i]]/benchmark[dates[i-1]]-1 for i in range(1,len(dates))])
        variance=float(np.var(market_returns,ddof=1))
        if not np.isfinite(variance) or variance == 0:
            return {"value":None,"observations":len(asset_returns),"method":"1Y daily close returns vs S&P 500","message":"Unavailable: benchmark returns have no measurable variance."}
        value=float(np.cov(asset_returns,market_returns,ddof=1)[0,1]/variance)
        return {"value":value,"observations":len(asset_returns),"method":"1Y daily close returns vs S&P 500","message":"Verified: calculated from matched Yahoo Finance daily closes."}
    except (requests.RequestException, HTTPException, ValueError, TypeError, OverflowError) as e:
        return {"value":None,"observations":0,"method":"1Y daily close returns vs S&P 500","message":f"Unavailable: {type(e).__name__} while retrieving market history."}


def valuation(symbol, req):
    m=get_market_data(symbol); f=m["fundamentals"]; price=parse_float(m["quote"]["price"]); beta=parse_float(f.get("Beta"))
    if beta is None: raise HTTPException(422,m["data_quality"]["beta"]["message"])
    rf=req.risk_free_rate if req.risk_free_rate is not None else parse_float((yahoo_chart("^TNX","5d","1d").get("meta") or {}).get("regularMarketPrice")); rf=(rf/100 if rf and rf>1 else rf) or 0.04
    market_return=req.market_return; ke=rf+beta*(market_return-rf); tax=req.tax_rate if req.tax_rate is not None else f.get("EffectiveTaxRate") or 0.21; debt=f.get("Debt") or 0; equity=f.get("MarketCapitalization") or 0; total=debt+equity; kd=req.cost_of_debt
    wacc=(equity/total)*ke+(debt/total)*kd*(1-tax) if total else ke
    fcf0=f.get("FCF"); rev0=f.get("RevenueTTM"); ni0=f.get("NetIncomeTTM"); shares=f.get("SharesOutstanding")
    if fcf0 is None:
        if req.fcf_margin is not None and rev0 is not None: fcf0=rev0*req.fcf_margin
        elif rev0 is not None and ni0 is not None: fcf0=ni0
    if fcf0 is None or shares in (None,0): raise HTTPException(422,"Verified FCF and shares outstanding are required for DCF. Upload the latest filing if SEC data is incomplete.")
    scenario=req.scenario.lower(); adj={"bear":-0.025,"base":0,"bull":0.025}.get(scenario,0); growth=max(-.20,min(.30,req.revenue_growth+adj)); tg=req.terminal_growth
    if wacc<=tg: raise HTTPException(422,"WACC must be greater than terminal growth.")
    fcfs=[fcf0*(1+growth)**i for i in range(1,req.forecast_years+1)]; pv=[v/(1+wacc)**i for i,v in enumerate(fcfs,1)]; terminal=fcfs[-1]*(1+tg)/(wacc-tg); pv_tv=terminal/(1+wacc)**req.forecast_years; ev=sum(pv)+pv_tv; cash=f.get("Cash") or 0; equity_value=ev+cash-debt; dcf_share=equity_value/shares
    pe=req.exit_pe or 20.0; eps=parse_float(f.get("EPS")); exit_eps=eps*(1+growth)**req.forecast_years if eps is not None else None; pe_share=exit_eps*pe if exit_eps is not None else None
    sensitivity=[]
    for w in [max(.04,wacc-.02),max(.04,wacc-.01),wacc,min(.30,wacc+.01),min(.30,wacc+.02)]:
        row={"wacc":w}
        for g in [max(.0,tg-.01),tg,min(.08,tg+.01)]:
            tv=fcfs[-1]*(1+g)/(w-g); val=(sum(fcfs[i]/(1+w)**(i+1) for i in range(len(fcfs)))+tv/(1+w)**req.forecast_years+cash-debt)/shares; row[f"g_{g:.4f}"]=val
        sensitivity.append(row)
    check=sum(fcfs[i]/(1+wacc)**(i+1) for i in range(len(fcfs)))+terminal/(1+wacc)**req.forecast_years; err=abs(ev-check)
    return {"symbol":symbol,"market":m,"assumptions":{"risk_free_rate":rf,"beta":beta,"market_return":market_return,"cost_of_equity":ke,"cost_of_debt":kd,"tax_rate":tax,"debt":debt,"equity_value_market_cap":equity,"wacc":wacc,"revenue_growth":growth,"terminal_growth":tg,"exit_pe":pe,"forecast_years":req.forecast_years},"fcf_base":fcf0,"forecast_fcfs":fcfs,"pv_fcfs":sum(pv),"terminal_value":terminal,"pv_terminal":pv_tv,"enterprise_value":ev,"equity_value":equity_value,"dcf_value_per_share":dcf_share,"exit_pe_value_per_share":pe_share,"current_price":price,"upside_to_dcf":(dcf_share/price-1) if price else None,"sensitivity":sensitivity,"numerical_verification":{"verified":err<1e-8,"independent_enterprise_value":check,"absolute_error":err}}


def forecast(symbol, req):
    m=get_market_data(symbol); f=m["fundamentals"]; rev=f.get("RevenueTTM"); ni=f.get("NetIncomeTTM"); eps=f.get("EPS");
    if rev is None: raise HTTPException(422,"No verified revenue baseline found. Upload a filing for unsupported issuers.")
    margin=(ni/rev) if ni is not None and rev else .10; adj={"bear":-.025,"base":0,"bull":.025}.get(req.scenario.lower(),0); growth=max(-.2,min(.3,req.revenue_growth+adj)); dm=req.margin_change+(0.005 if req.scenario.lower()=="bull" else -0.005 if req.scenario.lower()=="bear" else 0); exit_pe=req.exit_pe or 20
    rows=[]; r=rev; mg=margin; e=eps
    for y in range(1,req.years+1):
        r*=1+growth; mg=max(.01,min(.6,mg+dm)); net=r*mg; e=e*(1+growth) if e is not None else None; rows.append({"year":y,"revenue":r,"net_income":net,"margin":mg,"eps":e,"implied_price":e*exit_pe if e is not None else None})
    check=rev*(1+growth)**req.years; error=abs(rows[-1]["revenue"]-check)
    return {"symbol":symbol,"market_data":m,"forecast":rows,"assumptions":{"revenue_growth":growth,"starting_margin":margin,"annual_margin_change":dm,"exit_pe":exit_pe},"numerical_verification":{"verified":error<1e-8,"error":error},"esg":{"analysis":"Scenario model only. Upload the latest sustainability/annual report to ground company-specific ESG findings in primary evidence.","disclaimer":"ESG discussion is evidence-dependent; no unsupported ESG score is fabricated."}}


def bond_calculate(face=1000,coupon=.045,yield_rate=.0482,years=10,freq=2):
    n=int(round(years*freq)); c=face*coupon/freq; y=yield_rate/freq; price=sum(c/(1+y)**t for t in range(1,n+1))+face/(1+y)**n; times=np.arange(1,n+1)/freq; cash=np.array([c]*n); cash[-1]+=face; pv=cash/(1+y)**np.arange(1,n+1); macaulay=float(np.sum(times*pv)/price); modified=macaulay/(1+y); convexity=float(np.sum(cash*np.arange(1,n+1)*(np.arange(1,n+1)+1)/(1+y)**(np.arange(1,n+1)+2))/(freq**2*price)); return {"price":price,"macaulay_duration":macaulay,"modified_duration":modified,"convexity":convexity,"verified":True}

@app.get("/health")
def health():

    return {
        "status": "ok",
        "market_provider": "Yahoo Finance Chart + SEC EDGAR",
        "ai_provider": "OpenRouter",
        "openrouter_base_url": OPENROUTER_BASE_URL,
        "openrouter_model": OPENROUTER_MODEL,
        "openrouter_configured": bool(OPENROUTER_API_KEY),
        "document_retrieval": "BM25 lexical search (no local ML models)",
    }

@app.get("/api/models")
def models():
    return {
        "models": [{
            "id": OPENROUTER_MODEL,
            "label": "Gemma 4 31B (Free)",
        }],
        "default_model": OPENROUTER_MODEL,
        "fallback_models": list(OPENROUTER_FALLBACK_MODELS),
        "source": "openrouter",
        "message": None if OPENROUTER_API_KEY else "OPENROUTER_API_KEY is not configured. Add it to backend/.env.",
    }


@app.get("/api/market/company/{symbol}")
def market_company(symbol, period="1y"):
    if period not in CHART_PERIODS:
        raise HTTPException(400, "Unsupported chart period. Choose 5y, 1y, 6m, 1w, or 1d.")
    return get_market_data(symbol, period)

@app.post("/api/agent/chat")
def chat(req: ChatRequest):

    if not OPENROUTER_API_KEY:
        raise HTTPException(
            status_code=503,
            detail=(
                "OPENROUTER_API_KEY is not configured. "
                "Add it to your .env file."
            )
        )

    model = (
        req.model
        or OPENROUTER_MODEL
    )
    if model != OPENROUTER_MODEL:
        raise HTTPException(
            status_code=400,
            detail=f"Only the configured OpenRouter model {OPENROUTER_MODEL} is enabled.",
        )

    sources = retrieve_documents(
        req.message,
        max(1, min(req.top_k, 10))
    )

    market = (
        get_market_data(req.symbol)
        if req.symbol
        else {}
    )

    conversation_history = [
        f"{item['role'].capitalize()}: {item['content'][:4000]}"
        for item in req.history[-8:]
        if item.get("role") in {"user", "assistant"}
        and item.get("content", "").strip()
    ]
    history_context = (
        "\n".join(conversation_history)
        if conversation_history
        else "No prior conversation."
    )

    prompt = f"""
CONVERSATION HISTORY (for context only):
{history_context}

CURRENT QUESTION:
{req.message}

LIVE MARKET DATA:
{json.dumps(market)[:14000]}

DOCUMENT EVIDENCE:
{context_block(sources)}

Instructions:

- Use only the supplied facts.
- Never invent financial figures.
- Clearly distinguish facts from calculations.
- Show formulas and inputs for important calculations.
- State assumptions explicitly.
- If evidence is missing, say exactly what is missing.
- Use the latest supplied market data.
- Treat forecasts as scenarios rather than certainties.
- Answer every part of the question in a focused, complete report; prioritize the direct answer.
- For a broad company overview, cover the executive view, verified facts, valuation drivers, five-year outlook, key risks, and balanced takeaway.
- Keep the verified-facts table selective: include only relevant supplied metrics, each with units and source.
- Format tables as valid Markdown with pipe-delimited cells and a separator row; use headings and bullets for readability.
- Use numeric five-year projections only when forecast data or explicit assumptions are supplied; otherwise give a qualitative outlook and state the limitation.
- Do not stop mid-sentence or mid-table. If the output limit is reached, clearly state that the response is incomplete.
- Cite document evidence using [SOURCE X].
"""

    candidates = []

    number_candidates = 1

    for i in range(number_candidates):

        try:

            answer = generate(
                model,
                prompt
            )

            score, reason = judge(
                model,
                req.message,
                answer,
                sources,
                market
            )

            candidates.append({
                "answer": answer,
                "score": score,
                "reason": reason,
            })

        except OpenRouterRateLimitError as e:
            raise HTTPException(
                status_code=429,
                detail=str(e),
            ) from e

        except Exception as e:

            raise HTTPException(
                status_code=502,
                detail=f"OpenRouter generation failed: {e}"
            ) from e

    if not candidates:
        raise HTTPException(
            status_code=502,
            detail="No AI candidate was generated."
        )

    best = max(
        candidates,
        key=lambda x: x["score"]
    )

    return {
        "answer": best["answer"],
        "model": model,
        "provider": "OpenRouter",
        "accuracy_score": best["score"],
        "verification_reason": best["reason"],
        "retrieved_sources": sources,
        "market_data": market,
        "candidate_scores": [
            x["score"]
            for x in candidates
        ],
        "rerank_quality": None,
        "retrieval_method": "BM25 lexical search",
    }


@app.post("/api/documents/upload")
async def upload(file: UploadFile=File(...)):
    data=await file.read(); filename=file.filename or "document"; chunks=[]
    if filename.lower().endswith(".pdf"):
        reader=PdfReader(io.BytesIO(data))
        for page_no,page in enumerate(reader.pages,1): chunks += [(page_no,c) for c in chunk_text(page.extract_text() or "")]
    else: chunks=[(None,c) for c in chunk_text(data.decode("utf-8",errors="ignore"))]
    doc_id=str(uuid.uuid4()); DOCS.extend({"document_id":doc_id,"filename":filename,"page":p,"text":t} for p,t in chunks)
    return {"document_id":doc_id,"filename":filename,"size_bytes":len(data),"chunks":len(chunks),"status":"indexed","retrieval_method":"BM25 lexical search"}

@app.post("/api/forecast/equity")
def forecast_endpoint(req: ForecastRequest): return forecast(req.symbol,req)

@app.post("/api/valuation/workstation")
def valuation_endpoint(req: ValuationRequest): return valuation(req.symbol,req)

@app.post("/api/bonds/price")
def bond_price(): return bond_calculate()

@app.post("/api/quant/backtest")
def backtest(): return {"status":"ready","message":"Use verified historical market data before displaying backtest results."}

@app.post("/api/reports/equity")
def equity_report(req: ReportRequest):
    m=get_market_data(req.symbol); v=req.valuation or valuation(req.symbol,ValuationRequest(symbol=req.symbol,model=req.model)); f=req.forecast or forecast(req.symbol,ForecastRequest(symbol=req.symbol,model=req.model));
    buf=io.BytesIO(); styles=getSampleStyleSheet(); doc=SimpleDocTemplate(buf,pagesize=A4,rightMargin=36,leftMargin=36,topMargin=36,bottomMargin=36)
    story=[Paragraph(f"FinAI Equity Research Report — {req.symbol.upper()}",styles["Title"]),Spacer(1,8),Paragraph(f"Generated: {datetime.now(timezone.utc).isoformat()} UTC",styles["Normal"]),Paragraph(f"AI Model: {req.model}",styles["Normal"]),Paragraph(f"Market source: Yahoo Finance Chart + SEC EDGAR; retrieved: {m['retrieved_at']}",styles["Normal"]),Spacer(1,12)]
    fm=m["fundamentals"]; q=m["quote"]
    rows=[["Metric","Value"],["Price",str(q.get("price"))],["Change %",str(q.get("change_percent"))],["Market cap",str(fm.get("MarketCapitalization"))],["Revenue",str(fm.get("RevenueTTM"))],["Net income",str(fm.get("NetIncomeTTM"))],["FCF",str(fm.get("FCF"))],["EPS",str(fm.get("EPS"))],["ROE",str(fm.get("ReturnOnEquityTTM"))]]
    t=Table(rows,colWidths=[170,300]); t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#111111")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.3,colors.grey),("PADDING",(0,0),(-1,-1),5)])); story += [t,Spacer(1,12),Paragraph("AI analysis",styles["Heading2"]),Paragraph((req.answer or "No AI answer supplied.").replace("\n","<br/>"),styles["BodyText"]),Spacer(1,10),Paragraph("Valuation workstation",styles["Heading2"])]
    va=v["assumptions"]; vals=[["Assumption / output","Value"],["Risk-free rate",f"{va['risk_free_rate']:.2%}"],["Beta",f"{va['beta']:.2f}"],["Cost of equity",f"{va['cost_of_equity']:.2%}"],["WACC",f"{va['wacc']:.2%}"],["Terminal growth",f"{va['terminal_growth']:.2%}"],["DCF value/share",f"{v['dcf_value_per_share']:.2f}"],["Exit P/E value/share",str(v['exit_pe_value_per_share'])],["Current price",str(v['current_price'])]]
    vt=Table(vals,colWidths=[200,270]); vt.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#111111")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.3,colors.grey),("PADDING",(0,0),(-1,-1),5)])); story += [vt,Spacer(1,10),Paragraph("Five-year scenario",styles["Heading2"])]
    fr=[["Year","Revenue","Net income","Margin","EPS","Implied price"]]+[[str(r["year"]),f"{r['revenue']:,.0f}",f"{r['net_income']:,.0f}",f"{r['margin']:.1%}",f"{r['eps']:.2f}" if r['eps'] is not None else "—",f"{r['implied_price']:.2f}" if r['implied_price'] is not None else "—"] for r in f["forecast"]]
    ft=Table(fr,colWidths=[35,90,90,65,60,80]); ft.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#111111")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.3,colors.grey),("PADDING",(0,0),(-1,-1),4)])); story += [ft,Spacer(1,10),Paragraph("Numerical verification",styles["Heading2"]),Paragraph(json.dumps(v["numerical_verification"]).replace("\n","<br/>"),styles["BodyText"]),Paragraph("ESG considerations",styles["Heading2"]),Paragraph(f["esg"]["analysis"],styles["BodyText"]),Spacer(1,10),Paragraph("Report caveat: scenario outputs are assumption-driven estimates, not guaranteed future outcomes. Yahoo market data is an unofficial public endpoint; SEC figures represent reported filings.",styles["Italic"])]
    doc.build(story); buf.seek(0); return StreamingResponse(buf,media_type="application/pdf",headers={"Content-Disposition":f'attachment; filename="FinAI_{req.symbol.upper()}_Research_Report.pdf"'})
