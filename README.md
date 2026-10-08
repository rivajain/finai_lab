# FinAI Research Lab — OpenRouter + Verified Market Data

## Market-data architecture

- **Yahoo Finance chart endpoint (server-side)** for current/recent prices and historical OHLCV.
- **SEC EDGAR XBRL company facts** for US issuer fundamentals when a CIK/ticker mapping is available.
- **Alpha Vantage is optional enrichment only**. If its API key is absent, rate-limited, or fails, the app continues using Yahoo + SEC.
- Reports record the provider and retrieval timestamp.

Yahoo's chart endpoint is an unofficial public endpoint, so treat its quotes as potentially delayed and respect provider terms/rate limits. Historical OHLCV comes from the same chart endpoint.

## Setup

### Configure OpenRouter

Create an OpenRouter API key, then prepare the backend environment file:

```powershell
Copy-Item backend\.env.example backend\.env
```

Set `OPENROUTER_API_KEY` in `backend\.env`. The default primary model is [`google/gemma-4-31b-it:free`](https://openrouter.ai/google/gemma-4-31b-it:free). If its provider is rate-limited or unavailable, OpenRouter automatically tries the free fallback models in `OPENROUTER_FALLBACK_MODELS`, in order. You can change the comma-separated fallback model IDs there; keep the `:free` suffix to avoid routing fallback requests to paid models. Never commit or expose the API key in frontend code. Free model availability and usage are subject to provider limits and can change; fallback routing improves availability but does not guarantee unlimited inference.

### Backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Frontend

In a second PowerShell window:

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173.

### Docker deployment

Install Docker Desktop (Windows) or Docker Engine (Linux), configure `backend\.env` as described above, then run from the repository root:

```powershell
docker compose up --build -d
```

Open `http://localhost:8080`. Compose passes the backend environment file only to the backend container; the OpenRouter key is not included in frontend assets. The default port binding is localhost-only. Before internet exposure, configure a TLS-enabled, authenticated reverse proxy and set `FRONTEND_ORIGIN` and `OPENROUTER_SITE_URL` to the public site origin.

For platforms such as Vercel, deploy the frontend and backend separately. Set the frontend's `VITE_API_URL` to the HTTPS backend URL, and configure the backend's `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, and `FRONTEND_ORIGIN` in the hosting provider's server-side environment settings. Do not put the API key in a `VITE_` variable or expose it to browser code.

## Equity workflow

1. Enter a ticker such as `AAPL`.
2. Click **Load live data**.
3. The backend retrieves market data from Yahoo and US financial facts from SEC EDGAR where available. The price-history chart controls select 5-year, 1-year, 6-month, 1-week, or 1-day views.
4. Review verified company metrics and the SEC annual revenue/net income chart shown beneath them. The Dashboard's research-performance illustration is sample index data, not actual market, ticker, or portfolio performance.
5. Upload filings if desired.
6. Ask the equity agent a question using the configured OpenRouter model.
7. Retrieval + CrossEncoder reranking selects evidence.
8. Multiple answer candidates are generated and independently judged.
9. Deterministic calculations are performed by Python rather than the LLM.
10. Download the PDF report containing the answer, data provenance, model, timestamps, and verification metadata.

## Important accuracy note

The verification score measures evidence support and numerical consistency. It is not a guarantee that an answer is factually true. Financial data should always be checked against the cited provider and source filing before investment use.

## Five-year analyst outlook + ESG

The Equity Research page supports a five-year scenario outlook. The user can choose Bear/Base/Bull and explicitly set revenue growth and annual margin change. The backend computes five years of revenue, net income, margin, EPS (when a verified baseline EPS exists), and an implied price using an explicit exit P/E assumption. It independently recomputes the revenue path and exposes a numerical verification result.

The ESG section is evidence-aware: it uses uploaded annual/sustainability reports when available and asks the configured model to discuss Environmental, Social and Governance considerations, financially material risks/opportunities, disclosure gaps, and monitoring metrics. It does not invent ESG scores or emissions and treats missing disclosure as unknown.

Questions containing terms such as `5-year`, `five-year`, `forecast`, or `outlook` also inject the deterministic five-year scenario data into the AI analyst context.

The downloadable equity PDF includes the live data snapshot, AI analysis, five-year scenario table, assumptions, numerical verification, ESG considerations, model name, and source/timestamp metadata.

## Frontend design

The frontend uses an institutional research-terminal layout with company/research tabs, compact KPI cards, explicit assumptions, evidence/document status, and a dedicated reports workspace. It does not copy third-party branding or proprietary content.

Research reports can be uploaded from AI Equity Research and from the Reports workspace. Uploaded documents are indexed by the backend and used for retrieval/reranking.
