# FinAI Research Lab — Hugging Face + Verified Market Data

This version does **not** depend on Alpha Vantage for the research workflow.

## Market-data architecture

- **Yahoo Finance chart endpoint (server-side)** for current/recent prices and historical OHLCV.
- **SEC EDGAR XBRL company facts** for US issuer fundamentals when a CIK/ticker mapping is available.
- **Alpha Vantage is optional enrichment only**. If its API key is absent, rate-limited, or fails, the app continues using Yahoo + SEC.
- Reports record the provider and retrieval timestamp.

Yahoo's chart endpoint is an unofficial public endpoint, so treat its quotes as potentially delayed and respect provider terms/rate limits. The app therefore labels provenance instead of calling the data guaranteed real-time. Historical OHLCV comes from the same chart endpoint.

## Setup

### Backend
```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload --port 8000
```

Only `HF_TOKEN` is required for AI generation. Alpha Vantage is optional.

### Frontend
```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173.

## Equity workflow

1. Select a Hugging Face model.
2. Enter a ticker such as `AAPL`.
3. Click **Load live data**.
4. The backend retrieves market data from Yahoo and US financial facts from SEC EDGAR where available.
5. Upload filings if desired.
6. Ask the equity agent a question.
7. Retrieval + CrossEncoder reranking selects evidence.
8. Multiple model candidates are generated and independently judged.
9. Deterministic calculations are performed by Python rather than the LLM.
10. Download the PDF report containing the answer, data provenance, model, timestamps and verification metadata.

## Important accuracy note

The verification score measures evidence support and numerical consistency. It is not a guarantee that an answer is factually true. Financial data should always be checked against the cited provider and source filing before investment use.

## Five-year analyst outlook + ESG

The Equity Research page now supports a five-year scenario outlook. The user can choose Bear/Base/Bull and explicitly set revenue growth and annual margin change. The backend computes five years of revenue, net income, margin, EPS (when a verified baseline EPS exists), and an implied price using an explicit exit P/E assumption. It independently recomputes the revenue path and exposes a numerical verification result.

The ESG section is evidence-aware: it uses uploaded annual/sustainability reports when available and asks the selected Hugging Face model to discuss Environmental, Social and Governance considerations, financially material risks/opportunities, disclosure gaps, and monitoring metrics. It does not invent ESG scores or emissions and treats missing disclosure as unknown.

Questions containing terms such as `5-year`, `five-year`, `forecast`, or `outlook` also inject the deterministic five-year scenario data into the AI analyst context.

The downloadable equity PDF includes the live data snapshot, AI analysis, five-year scenario table, assumptions, numerical verification, ESG considerations, model name, and source/timestamp metadata.


## Frontend design update
The frontend now uses an institutional research-terminal layout inspired by the information architecture of professional valuation platforms: company/research tabs, compact KPI cards, explicit assumptions, evidence/document status, and a dedicated reports workspace. It does not copy ValueInvesting.io branding or proprietary content.

Research reports can still be uploaded directly from AI Equity Research and from the Reports workspace. Uploaded documents are indexed by the backend and used by retrieval/reranking.
