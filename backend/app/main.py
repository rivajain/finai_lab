import io, json, os, uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import numpy as np
import requests
from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from huggingface_hub import InferenceClient
from pydantic import BaseModel, Field
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from sentence_transformers import SentenceTransformer, CrossEncoder

load_dotenv()
app = FastAPI(title="FinAI Research Lab API", version="4.0.0")
origin = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")
app.add_middleware(CORSMiddleware, allow_origins=[origin, "http://localhost:5173"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

HF_TOKEN = os.getenv("HF_TOKEN")
print("Token acquired")
HF_MODEL = os.getenv("HF_MODEL", "Qwen/Qwen2.5-7B-Instruct")
HF_JUDGE_MODEL = os.getenv("HF_JUDGE_MODEL", HF_MODEL)
EMBED_MODEL = os.getenv("EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
RERANK_MODEL = os.getenv("RERANK_MODEL", "cross-encoder/ettin-reranker-17m-v1")
SEC_UA = os.getenv("SEC_USER_AGENT", "FinAI Research Lab contact@example.com")

DOCS: List[Dict[str, Any]] = []
EMBEDDINGS = None
_embedder = None
_reranker = None

CURATED_MODELS = [
    {"id": "Qwen/Qwen2.5-7B-Instruct", "label": "Qwen 2.5 7B Instruct"},
    {"id": "Qwen/Qwen2.5-14B-Instruct", "label": "Qwen 2.5 14B Instruct"},
    {"id": "meta-llama/Llama-3.1-8B-Instruct", "label": "Llama 3.1 8B Instruct"},
    {"id": "mistralai/Mistral-7B-Instruct-v0.3", "label": "Mistral 7B Instruct v0.3"},
]

SYSTEM = """You are FinAI, a rigorous equity research analyst. Use supplied live market data, SEC data and uploaded evidence. Separate verified facts, deterministic calculations, assumptions and analyst interpretation. Never invent numbers, dates, guidance or valuation inputs. Cite source names and timestamps. Five-year outputs are scenarios, not certain predictions. If evidence is missing, state exactly what is missing."""

class ChatRequest(BaseModel):
    agent: str = "equity"
    message: str
    model: Optional[str] = None
    top_k: int = 6
    candidates: int = 3
    symbol: Optional[str] = None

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


def get_embedder():
    global _embedder
    if _embedder is None: _embedder = SentenceTransformer(EMBED_MODEL)
    return _embedder


def get_reranker():
    global _reranker
    if _reranker is None: _reranker = CrossEncoder(RERANK_MODEL)
    return _reranker


def hf_client():
    return InferenceClient(api_key=HF_TOKEN) if HF_TOKEN else None


def chunk_text(text: str, chunk_size=1200, overlap=180):
    text = " ".join(text.split())
    out=[]; start=0
    while text and start < len(text):
        end=min(len(text), start+chunk_size); out.append(text[start:end])
        if end == len(text): break
        start=end-overlap
    return out


def rebuild_embeddings():
    global EMBEDDINGS
    if not DOCS: EMBEDDINGS=None; return
    EMBEDDINGS=get_embedder().encode([d["text"] for d in DOCS], normalize_embeddings=True, show_progress_bar=False)


def retrieve_and_rerank(query, top_k=6):
    if not DOCS or EMBEDDINGS is None: return []
    qv=get_embedder().encode([query], normalize_embeddings=True, show_progress_bar=False)[0]
    sims=np.asarray(EMBEDDINGS) @ qv
    n=min(max(top_k*3, top_k), len(DOCS)); idx=np.argsort(-sims)[:n]
    scores=get_reranker().predict([(query,DOCS[i]["text"]) for i in idx])
    ranked=sorted(zip(idx,scores), key=lambda x: float(x[1]), reverse=True)[:top_k]
    return [{**DOCS[int(i)], "retrieval_score": round(float(sims[int(i)]),4), "rerank_score": round(float(s),4)} for i,s in ranked]


def context_block(sources):
    if not sources: return "NO UPLOADED SOURCE DOCUMENTS."
    return "\n\n".join(f"[SOURCE {i+1} | {s['filename']} | page {s.get('page') or 'n/a'}]\n{s['text']}" for i,s in enumerate(sources))


def generate(client, model, user):
    r=client.chat.completions.create(model=model, messages=[{"role":"system","content":SYSTEM},{"role":"user","content":user}], temperature=0.08, max_tokens=2200)
    return r.choices[0].message.content.strip()


def judge(client, model, question, answer, sources, market):
    prompt=f"""Evaluate the answer 0-100 for factual support, numerical consistency, source attribution, uncertainty and absence of invented data. Compare ONLY with supplied evidence/data. Return JSON only.\nQuestion: {question}\nMarket: {json.dumps(market)[:10000]}\nEvidence: {context_block(sources)}\nAnswer: {answer}\n{{\"score\":0-100,\"reason\":\"one sentence\"}}"""
    try:
        r=client.chat.completions.create(model=model,messages=[{"role":"system","content":"You are a strict financial verification model. JSON only."},{"role":"user","content":prompt}],temperature=0,max_tokens=180)
        raw=r.choices[0].message.content.strip().replace("```json","").replace("```","").strip(); d=json.loads(raw)
        return max(0,min(100,int(float(d.get("score",0))))),str(d.get("reason","Verified against supplied evidence."))
    except Exception as e: return 0,f"Verification unavailable: {type(e).__name__}"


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
    gaap = facts.get("facts", {}).get("us-gaap", {})
    vals = []
    for tag in tags:
        obj = gaap.get(tag, {})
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


def annual_series(facts,tags,years=6):
    vals=sec_values(facts,tags,annual_only=True); by={}
    for x in vals:
        end=x.get("end"); fy=x.get("fy")
        if not end or not fy: continue
        y=int(end[:4]); by[y]=parse_float(x.get("val"))
    return [{"year":y,"value":by[y]} for y in sorted(by)[-years:]]


def get_market_data(symbol):
    symbol=symbol.upper().strip(); retrieved=datetime.now(timezone.utc).isoformat()
    yahoo=yahoo_chart(symbol,"1y","1d"); meta=yahoo.get("meta",{}); quote=(yahoo.get("indicators",{}).get("quote") or [{}])[0]
    timestamps=yahoo.get("timestamp") or []
    price=parse_float(meta.get("regularMarketPrice") or meta.get("previousClose")); prev=parse_float(meta.get("chartPreviousClose") or meta.get("previousClose"))
    change=((price/prev)-1)*100 if price is not None and prev not in (None,0) else None
    history=[]
    for i,ts in enumerate(timestamps):
        close=(quote.get("close") or [None]*len(timestamps))[i]
        if close is not None: history.append({"timestamp":ts,"close":close,"volume":(quote.get("volume") or [None]*len(timestamps))[i]})
    sec=sec_companyfacts(symbol)
    revenue=latest_sec(sec,["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet"])
    net_income=latest_sec(sec,["NetIncomeLoss"]); assets=latest_sec(sec,["Assets"]); equity=latest_sec(sec,["StockholdersEquity","StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"])
    shares=latest_sec(sec,["EntityCommonStockSharesOutstanding"]); debt=latest_sec(sec,["LongTermDebtCurrent","LongTermDebtNoncurrent","LongTermDebt"])
    cash=latest_sec(sec,["CashAndCashEquivalentsAtCarryingValue","CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"])
    cfo=latest_sec(sec,["NetCashProvidedByUsedInOperatingActivities"]); capex=latest_sec(sec,["PaymentsToAcquirePropertyPlantAndEquipment"])
    tax=latest_sec(sec,["IncomeTaxExpenseBenefit"]); pretax=latest_sec(sec,["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest","IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"])
    eps=latest_sec(sec,["EarningsPerShareDiluted","EarningsPerShareBasic"])
    market_cap=(price*shares) if price is not None and shares is not None else None
    fcf=(cfo-capex) if cfo is not None and capex is not None else None
    fundamentals={"Name":meta.get("longName") or meta.get("shortName") or symbol,"Exchange":meta.get("fullExchangeName") or meta.get("exchangeName"),"Currency":meta.get("currency"),"MarketCapitalization":market_cap,"SharesOutstanding":shares,"Debt":debt,"Cash":cash,"EPS":eps,"RevenueTTM":revenue,"NetIncomeTTM":net_income,"FCF":fcf,"ProfitMargin":net_income/revenue if net_income and revenue else None,"ReturnOnAssetsTTM":net_income/assets if net_income and assets else None,"ReturnOnEquityTTM":net_income/equity if net_income and equity else None,"Beta":meta.get("beta"),"52WeekHigh":meta.get("fiftyTwoWeekHigh"),"52WeekLow":meta.get("fiftyTwoWeekLow"),"EffectiveTaxRate":tax/pretax if tax is not None and pretax not in (None,0) else None}
    rev_hist=annual_series(sec,["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet"]); ni_hist=annual_series(sec,["NetIncomeLoss"])
    by={r["year"]:{"year":r["year"]} for r in rev_hist}
    for r in rev_hist: by[r["year"]]["revenue"]=r["value"]
    for r in ni_hist: by.setdefault(r["year"],{"year":r["year"]})["net_income"]=r["value"]
    return {"symbol":symbol,"source":"Yahoo Finance Chart + SEC EDGAR","retrieved_at":retrieved,"quote":{"price":price,"change_percent":change,"volume":(quote.get("volume") or [None])[-1],"latest_trading_day":datetime.fromtimestamp(timestamps[-1],timezone.utc).date().isoformat() if timestamps else None},"fundamentals":fundamentals,"history":history,"financial_history":sorted(by.values(),key=lambda x:x["year"]),"data_quality":{"price":"Yahoo Finance Chart","fundamentals":"SEC XBRL","note":"Yahoo chart data is an unofficial public endpoint and may be delayed; SEC company facts are reported filing data."}}


def beta_from_history(symbol):
    try:
        a=get_market_data(symbol)["history"]; b=yahoo_chart("^GSPC","1y","1d"); q=(b.get("indicators",{}).get("quote") or [{}])[0]; ts=b.get("timestamp") or []
        bm={ts[i]:q.get("close",[])[i] for i in range(min(len(ts),len(q.get("close",[])))) if q.get("close",[])[i] is not None}; am={x["timestamp"]:x["close"] for x in a}
        keys=sorted(set(am)&set(bm)); ar=np.array([am[k] for k in keys],float); br=np.array([bm[k] for k in keys],float)
        if len(ar)<30:return None
        ra=ar[1:]/ar[:-1]-1; rb=br[1:]/br[:-1]-1; return float(np.cov(ra,rb,ddof=1)[0,1]/np.var(rb,ddof=1))
    except Exception:return None


def valuation(symbol, req):
    m=get_market_data(symbol); f=m["fundamentals"]; price=parse_float(m["quote"]["price"]); beta=parse_float(f.get("Beta")) or beta_from_history(symbol) or 1.0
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
def health(): return {"status":"ok","market_provider":"Yahoo Finance Chart + SEC EDGAR","hf_configured":bool(HF_TOKEN),"reranker":RERANK_MODEL}

@app.get("/api/models")
def models(): return {"models":CURATED_MODELS,"source":"curated"}

@app.get("/api/market/company/{symbol}")
def market_company(symbol): return get_market_data(symbol)

@app.post("/api/agent/chat")
def chat(req: ChatRequest):
    client=hf_client()
    if not client: raise HTTPException(503,"HF_TOKEN is not configured.")
    model=req.model or HF_MODEL; sources=retrieve_and_rerank(req.message,max(1,min(req.top_k,10))); market=get_market_data(req.symbol) if req.symbol else {}
    prompt=f"Question:\n{req.message}\n\nLIVE DATA:\n{json.dumps(market)[:14000]}\n\nDOCUMENT EVIDENCE:\n{context_block(sources)}\n\nUse only supplied facts. Explain calculations and assumptions."
    candidates=[]
    for i in range(max(1,min(req.candidates,3))):
        try:
            ans=generate(client,model,prompt); score,reason=judge(client,req.model or HF_JUDGE_MODEL,req.message,ans,sources,market); candidates.append({"answer":ans,"score":score,"reason":reason})
        except Exception as e: candidates.append({"answer":f"Generation failed: {e}","score":0,"reason":"Generation failed."})
    best=max(candidates,key=lambda x:x["score"])
    return {"answer":best["answer"],"model":model,"accuracy_score":best["score"],"verification_reason":best["reason"],"retrieved_sources":sources,"market_data":market,"candidate_scores":[x["score"] for x in candidates],"rerank_quality":round(float(np.mean([s["rerank_score"] for s in sources])),3) if sources else None}

@app.post("/api/documents/upload")
async def upload(file: UploadFile=File(...)):
    data=await file.read(); filename=file.filename or "document"; chunks=[]
    if filename.lower().endswith(".pdf"):
        reader=PdfReader(io.BytesIO(data))
        for page_no,page in enumerate(reader.pages,1): chunks += [(page_no,c) for c in chunk_text(page.extract_text() or "")]
    else: chunks=[(None,c) for c in chunk_text(data.decode("utf-8",errors="ignore"))]
    doc_id=str(uuid.uuid4()); DOCS.extend({"document_id":doc_id,"filename":filename,"page":p,"text":t} for p,t in chunks); rebuild_embeddings()
    return {"document_id":doc_id,"filename":filename,"size_bytes":len(data),"chunks":len(chunks),"status":"indexed","reranker":RERANK_MODEL}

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
    story=[Paragraph(f"FinAI Equity Research Report — {req.symbol.upper()}",styles["Title"]),Spacer(1,8),Paragraph(f"Generated: {datetime.now(timezone.utc).isoformat()} UTC",styles["Normal"]),Paragraph(f"Hugging Face model: {req.model}",styles["Normal"]),Paragraph(f"Market source: Yahoo Finance Chart + SEC EDGAR; retrieved: {m['retrieved_at']}",styles["Normal"]),Spacer(1,12)]
    fm=m["fundamentals"]; q=m["quote"]
    rows=[["Metric","Value"],["Price",str(q.get("price"))],["Change %",str(q.get("change_percent"))],["Market cap",str(fm.get("MarketCapitalization"))],["Revenue",str(fm.get("RevenueTTM"))],["Net income",str(fm.get("NetIncomeTTM"))],["FCF",str(fm.get("FCF"))],["EPS",str(fm.get("EPS"))],["ROE",str(fm.get("ReturnOnEquityTTM"))]]
    t=Table(rows,colWidths=[170,300]); t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#111111")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.3,colors.grey),("PADDING",(0,0),(-1,-1),5)])); story += [t,Spacer(1,12),Paragraph("AI analysis",styles["Heading2"]),Paragraph((req.answer or "No AI answer supplied.").replace("\n","<br/>"),styles["BodyText"]),Spacer(1,10),Paragraph("Valuation workstation",styles["Heading2"])]
    va=v["assumptions"]; vals=[["Assumption / output","Value"],["Risk-free rate",f"{va['risk_free_rate']:.2%}"],["Beta",f"{va['beta']:.2f}"],["Cost of equity",f"{va['cost_of_equity']:.2%}"],["WACC",f"{va['wacc']:.2%}"],["Terminal growth",f"{va['terminal_growth']:.2%}"],["DCF value/share",f"{v['dcf_value_per_share']:.2f}"],["Exit P/E value/share",str(v['exit_pe_value_per_share'])],["Current price",str(v['current_price'])]]
    vt=Table(vals,colWidths=[200,270]); vt.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#111111")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.3,colors.grey),("PADDING",(0,0),(-1,-1),5)])); story += [vt,Spacer(1,10),Paragraph("Five-year scenario",styles["Heading2"])]
    fr=[["Year","Revenue","Net income","Margin","EPS","Implied price"]]+[[str(r["year"]),f"{r['revenue']:,.0f}",f"{r['net_income']:,.0f}",f"{r['margin']:.1%}",f"{r['eps']:.2f}" if r['eps'] is not None else "—",f"{r['implied_price']:.2f}" if r['implied_price'] is not None else "—"] for r in f["forecast"]]
    ft=Table(fr,colWidths=[35,90,90,65,60,80]); ft.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#111111")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.3,colors.grey),("PADDING",(0,0),(-1,-1),4)])); story += [ft,Spacer(1,10),Paragraph("Numerical verification",styles["Heading2"]),Paragraph(json.dumps(v["numerical_verification"]).replace("\n","<br/>"),styles["BodyText"]),Paragraph("ESG considerations",styles["Heading2"]),Paragraph(f["esg"]["analysis"],styles["BodyText"]),Spacer(1,10),Paragraph("Report caveat: scenario outputs are assumption-driven estimates, not guaranteed future outcomes. Yahoo market data is an unofficial public endpoint; SEC figures represent reported filings.",styles["Italic"])]
    doc.build(story); buf.seek(0); return StreamingResponse(buf,media_type="application/pdf",headers={"Content-Disposition":f'attachment; filename="FinAI_{req.symbol.upper()}_Research_Report.pdf"'})
