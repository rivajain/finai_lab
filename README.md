# FinAI Research Lab — OpenRouter + Verified Market Data

## Market-data architecture

- **Yahoo Finance chart endpoint (server-side)** for current/recent prices and historical OHLCV.
- **SEC EDGAR XBRL company facts** for US issuer fundamentals when a CIK/ticker mapping is available.
- **Alpha Vantage is optional enrichment only**. If its API key is absent, rate-limited, or fails, the app continues using Yahoo + SEC.
- Reports record the provider and retrieval timestamp.

Yahoo's chart endpoint is an unofficial public endpoint, so treat its quotes as potentially delayed and respect provider terms/rate limits. Historical OHLCV comes from the same chart endpoint.

## Running the app locally

You need **Python 3.11 or newer** and **Node.js 20 or newer**. The app runs as two programs, each in its own terminal: the backend (FastAPI, port 8000) and the frontend (Vite, port 5173).

### 1. Get the code

```bash
git clone https://github.com/rivajain/finai_lab.git
cd finai_lab
```

### 2. Add your keys

Copy the example settings file, then open `backend/.env` and fill it in.

macOS / Linux:

```bash
cp backend/.env.example backend/.env
```

Windows (PowerShell):

```powershell
Copy-Item backend\.env.example backend\.env
```

| Setting | Needed? | What it is |
|---|---|---|
| `OPENROUTER_API_KEY` | One AI key is **required** for the AI features: this, or `GROQ_API_KEY` or `GEMINI_API_KEY` | Free key from https://openrouter.ai/keys |
| `GROQ_API_KEY` | Recommended | Free key from https://console.groq.com/keys. Checks answers and takes over when OpenRouter's free daily limit (50 requests) runs out |
| `GEMINI_API_KEY` | Optional | Key from https://aistudio.google.com/apikey. Works on its own instead of OpenRouter, or as a backup |
| `SEC_CONTACT_EMAIL` | Recommended | Your email. SEC EDGAR asks automated clients to identify themselves; it is sent only to the SEC |

Without an AI key, the data pages (prices, filings, financials, dividends, insiders, Monte Carlo, bonds) still work; anything written by AI (analyst answers, memos, ESG and management assessments) needs at least one AI key. With two keys from different providers, each answer is checked by a different provider's model. `backend/.env` is git-ignored. Never commit it, and never put a key in a `VITE_` variable or anywhere in the frontend.

The default primary model is [`google/gemma-4-31b-it:free`](https://openrouter.ai/google/gemma-4-31b-it:free). OpenRouter tries the configured fallback models first, followed by built-in free-model alternatives, then makes up to two automatic retries for rate-limit responses. Keep the `:free` suffix on custom models to prevent routing requests to paid models. See *AI providers and rate limits* below for the other options.

### 3. Start the backend (terminal 1)

macOS / Linux:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Windows (PowerShell):

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Run `uvicorn` from inside `backend/`, which is where it reads `.env`. Check it at http://localhost:8000/health: it should return `"status":"ok"`.

### 4. Start the frontend (terminal 2)

```bash
cd frontend
npm install
npm run dev
```

### 5. Open the app

Go to http://localhost:5173. You land on the home page; **Open the lab** (or the *Fin AI | Research Lab* wordmark) takes you into the workspace. To begin, open **AI Equity Research**, choose a company and press **GO**.

Next time, skip the installs: activate the virtual environment and run `uvicorn` in one terminal, and `npm run dev` in the other.

### Troubleshooting

- **"Failed to fetch" (Chrome) or "Load failed" (Safari), or no data anywhere:** the backend isn't running, or isn't on port 8000. Check http://localhost:8000/health.
- **Changed `backend/.env` but nothing changed:** restart the backend. `--reload` reloads code changes, not `.env`.
- **AI answers say the model is rate-limited:** the free OpenRouter quota is used up for the day. Add `GROQ_API_KEY` (see above).
- **AI answers say a provider is overloaded (HTTP 503):** its free tier is busy. The app already retried twice; try again in a minute, or add a second key.
- **The frontend runs on a port other than 5173:** set `FRONTEND_ORIGIN=http://localhost:<port>` in `backend/.env` and restart the backend, or the browser will block its requests.
- **"SEC EDGAR did not respond":** the SEC site was briefly unavailable. Press *Try again*.

### Docker deployment

Install Docker Desktop (Windows) or Docker Engine (Linux), configure `backend\.env` as described above, then run from the repository root:

```powershell
docker compose up --build -d
```

Open `http://localhost:8080`. Compose passes the backend environment file only to the backend container; the OpenRouter key is not included in frontend assets. The default port binding is localhost-only. Before internet exposure, configure a TLS-enabled, authenticated reverse proxy and set `FRONTEND_ORIGIN` and `OPENROUTER_SITE_URL` to the public site origin.

### Deploy backend to Render and frontend to Vercel

Deploy these as two services from the same GitHub repository. Keep the FastAPI backend on Render; Vercel serves the frontend.

#### Backend on Render

1. In Render, choose **New → Web Service**, connect `rivajain/finai_lab`, and select the `backend` directory as the **Root Directory**.
2. Choose **Docker** as the runtime and use `Dockerfile` as the Dockerfile path. The Dockerfile listens on Render's `PORT` (defaulting to port 8000 for local Docker Compose).
3. Set the health-check path to `/health`.
4. Add these environment variables in Render's service settings:
   - `OPENROUTER_API_KEY`: your secret key (enter it directly in Render; never commit it).
   - `OPENROUTER_MODEL`: `google/gemma-4-31b-it:free`
   - `OPENROUTER_FALLBACK_MODELS`: `nvidia/nemotron-3-super-120b-a12b:free,nvidia/nemotron-3-ultra-550b-a55b:free,nvidia/nemotron-3.5-lightning:free,google/gemma-4-26b-a4b-it:free,liquid/lfm-2.5-2.6b:free,thinkingmachines/inkling-small:free`
   - `FRONTEND_ORIGIN`: the deployed Vercel frontend origin, e.g. `https://your-frontend.vercel.app` (no path or trailing slash; comma-separated origins are supported)
   - `OPENROUTER_SITE_URL`: the same frontend URL (optional, but recommended).
5. Create the service and wait for its first deploy. Confirm `https://your-backend.onrender.com/health` returns JSON with `"status":"ok"`.

Document search uses lightweight BM25 keyword ranking; it does not load local embedding or cross-encoder models and does not require Hugging Face downloads. Uploaded files and generated reports are saved under `backend/data` (set `FINAI_DATA_DIR` to move it; on Render attach a persistent disk there, or they are lost on redeploy) and re-indexed at startup. The search index itself is in process memory, so it is not shared across multiple instances. PostgreSQL with pgvector can make document storage persistent and shared, but it would not run or reduce the memory used by local transformer models; those models have been removed from the default backend.

#### Frontend on Vercel

1. In Vercel, import the same repository as a separate project and set **Root Directory** to `frontend`.
2. Use the Vite framework preset, build command `npm run build`, and output directory `dist`. The existing [frontend/vercel.json](./frontend/vercel.json) provides the SPA route rewrite.
3. Add the build-time environment variable `VITE_API_URL=https://your-backend.onrender.com` (no trailing slash or `/api`).
4. Deploy the frontend. Set the exact Vercel production origin in the Render `FRONTEND_ORIGIN` variable and redeploy the backend if necessary.
5. Test the Equity page and confirm the browser is calling the Render URL for `/api/models` and `/api/market/...`.

`VITE_API_URL` is embedded into the frontend at build time, so redeploy Vercel after changing it. Never use a `VITE_` name for `OPENROUTER_API_KEY` or place the key in Vercel's frontend project.

## Equity workflow

1. Open **AI Equity Research**, choose a company (type a name or ticker such as `AAPL`, or pick a suggestion) and press **GO**. Nothing loads until you do.
2. The backend retrieves market data from Yahoo and US financial facts from SEC EDGAR where available, and fetches the latest filings automatically. The price-history chart controls select 5-year, 1-year, 6-month, 1-week, or 1-day views.
3. Review the verified company metrics, then the tabs: Valuation, Financials & health, Dividends, Management & insiders, Forecast, ESG and Documents (see *Equity research tabs* below).
4. Upload your own documents if desired; they are searched together with the SEC filings, for that company only.
5. Ask the AI analyst a question using the configured OpenRouter model.
6. BM25 keyword search selects relevant evidence from the filings and your uploads.
7. One model writes the answer, citing its sources; a second model checks how well the sources support it.
8. Deterministic calculations are performed by Python rather than the LLM.
9. Download the PDF report containing the answer, data provenance, model, timestamps, and verification metadata.

## Important accuracy note

The verification score measures evidence support and numerical consistency. It is not a guarantee that an answer is factually true. Financial data should always be checked against the cited provider and source filing before investment use.

## Five-year analyst outlook + ESG

The Equity Research page supports a five-year scenario outlook. The user can choose Bear/Base/Bull and explicitly set revenue growth and annual margin change. The backend computes five years of revenue, net income, margin, EPS (when a verified baseline EPS exists), and an implied price using an explicit exit P/E assumption. It independently recomputes the revenue path and exposes a numerical verification result.

The ESG section is evidence-aware: it uses uploaded annual/sustainability reports when available and asks the configured model to discuss Environmental, Social and Governance considerations, financially material risks/opportunities, disclosure gaps, and monitoring metrics. It does not invent ESG scores or emissions and treats missing disclosure as unknown.

Questions containing terms such as `5-year`, `five-year`, `forecast`, or `outlook` also inject the deterministic five-year scenario data into the AI analyst context.

The downloadable equity PDF includes the live data snapshot, AI analysis, five-year scenario table, assumptions, numerical verification, ESG considerations, model name, and source/timestamp metadata.

## Monte Carlo simulation

The engines live in `backend/app/montecarlo.py` (pure numpy, no network calls). Every run takes an optional `seed` and always reports the seed it used, so results can be reproduced. Responses return summaries (percentile bands, histograms, 20 sample paths), never the raw simulation arrays.

### Historical performance — `POST /api/quant/historical`

Realised buy-and-hold statistics for the Quant page (`backend/app/quant.py`), from the same Yahoo closes (`lookback`: `1y` daily or `5y` weekly): compound annual return, annualised volatility, Sharpe ratio against the 10-year Treasury yield (or `risk_free_rate`), maximum drawdown with peak, trough and recovery dates, and a growth-of-$100 and drawdown series for charts. Dividends are excluded.

The Quant page runs this and the price simulation together: "What happened" shows the historical figures, "What could happen" the simulation, with percentiles described in plain words (bad case = only 1 in 20 paths did worse, typical = median, good case = only 1 in 20 did better).

### Price paths — `POST /api/quant/montecarlo`

Simulates future prices from Yahoo closes (`lookback`: `1y` daily or `5y` weekly) over `horizon_days` trading days.

- `method`: `bootstrap` (default; resamples historical returns, keeping fat tails and skew), `gbm` (normal log returns) or `student_t` (fat-tailed shocks scaled to historical volatility, `dof` > 2).
- `drift`: `historical` (mean past log return), `risk_neutral` (10-year Treasury yield, or `risk_free_rate`) or `custom` (`expected_return`, annual and continuously compounded). The response reports `drift_standard_error_annual`: one year of data pins down the drift only to roughly ±σ, so treat a historical drift with caution.
- Outputs: terminal-price percentiles, percentile bands over time for a fan chart, horizon VaR/CVaR at 95%, share of paths ending in a loss, max-drawdown distribution and a histogram.
- Check: the simulated mean terminal price is compared with its closed form (GBM and bootstrap) and must fall within 4 standard errors.

### Probabilistic DCF — `POST /api/valuation/montecarlo`

Accepts every `/api/valuation/workstation` field (including `scenario`) and re-runs the same DCF `n_sims` times with uncertain inputs:

| Input | Distribution (defaults) |
|---|---|
| Long-run growth | Normal, `growth_sd` 3%, plus `growth_year_sd` 2% noise each year, clamped to −20%…30% |
| Terminal growth | Normal, `terminal_growth_sd` 0.5%, correlated with growth (`growth_terminal_corr` 0.5) |
| Beta | Normal, `beta_se` defaulting to the regression standard error |
| Market return | Normal, `market_return_sd` 1.5% |
| Cost of debt | Normal, `cost_of_debt_sd` 0.5%, floored at 0 |

Draws where WACC − terminal growth is below `min_wacc_spread` (1%) are rejected and redrawn; the response reports how many. Outputs: value-per-share percentiles and histogram, share of simulations above the current price, input percentiles, and rank correlations of each input with value (a tornado-style ranking of drivers). Check: the vectorised engine evaluated at the central inputs must equal the deterministic workstation DCF.

Pass either result as `monte_carlo` to `POST /api/reports/equity` to add a Monte Carlo section to the PDF.

Simulated distributions follow from the stated model and assumptions; they are not real-world probabilities.

### Tests

```powershell
cd backend
pip install -r requirements-dev.txt
python -m pytest
```

The tests are offline: the API tests replace Yahoo and SEC calls with synthetic data.

## Frontend design

The frontend uses an institutional research-terminal layout with company/research tabs, compact KPI cards, explicit assumptions, evidence/document status, and a dedicated reports workspace. It does not copy third-party branding or proprietary content.

Documents can be uploaded from AI Equity Research, M&A Due Diligence and the Reports page. See *Reports & documents library* below.

Numbers are formatted in one place, `frontend/src/format.ts`: amounts are shortened with K / M / B / T and the currency symbol (`478834000000` → `$478.83B`), share prices and per-share figures keep cents (`$1,234.50`), negatives use a true minus sign (`−$2.30M`), and changes carry an explicit sign (`+5.0%`). Random seeds and filing IDs are left in full, since they are identifiers.

The sidebar is text-only. Under it, a card shows the company the open tab is about: logo, listing, price, change since the previous close and market cap. Each tab has its own: AI Equity Research after GO, Valuation Workstation, Quant Factor Lab and the Monte Carlo DCF after a run, and M&A Due Diligence two square tiles (acquirer and target) after the deal analysis. Switching tabs switches the card, and a tab with nothing run shows none. Clicking a card opens that company in AI Equity Research; the × clears the tab's company and its results. Prices and market caps the page didn't already load come from `GET /api/quote/{symbol}` (one 5-day price request plus the cached SEC share count, kept a minute). Logos come through `GET /api/logo/{symbol}`, which fetches each one once from Financial Modeling Prep's public logo images and keeps it in memory (the browser never calls that site); without a logo the card shows the company's initials.

The public home page (`#/`) has:

- **A walkthrough video** in the hero: a 32-second recording of the real app (NVIDIA: load the company, Financials & health, Dividends, a valuation, a Monte Carlo simulation), with chapter buttons. It plays muted, only while on screen, and not at all for visitors who ask their system for reduced motion.
- **Inside one company**: floating logo bubbles (AAPL, NVDA, COKE, AMZN, GOOGL, MSFT, KO, TSLA). Clicking one loads that company's income-flow chart, financial health checklist and dividend figures live; each card opens the tab in AI Equity Research.
- **How a piece of research flows**: seven steps, from picking a company to writing it up. The steps advance on their own; hovering over or focusing a step shows what you do there, the functions, what you get and the data used. Clicking opens that tool.

### Home page walkthrough video

`frontend/public/media/workflow.mp4` and `workflow-poster.jpg` are recorded from the running app, so re-record them after visible UI changes. With the backend on :8000 and Vite on :5173:

```bash
mkdir -p /tmp/walkthrough && node tools/record-walkthrough/record.mjs /tmp/walkthrough about:blank   # Chrome, headless; writes frames/
python3 -m venv /tmp/rec-venv && /tmp/rec-venv/bin/pip install imageio-ffmpeg                       # bundled ffmpeg
/tmp/rec-venv/bin/python tools/record-walkthrough/encode.py /tmp/walkthrough/frames frontend/public/media/workflow.mp4 1.3
"$(/tmp/rec-venv/bin/python -c 'import imageio_ffmpeg as f; print(f.get_ffmpeg_exe())')" -y -ss 7.5 -i frontend/public/media/workflow.mp4 -frames:v 1 -q:v 4 frontend/public/media/workflow-poster.jpg
```

The script does one warm-up pass first so the recorded pass does not wait on network calls. If the timing changes, update `CHAPTERS` in `frontend/src/home.tsx`.

## Equity research tabs and automatic SEC filings

The AI Equity Research page tabs are live. Filings are fetched for the loaded ticker automatically; nothing has to be uploaded for US SEC filers. Companies that do not file with the SEC (and sustainability reports, which are not on EDGAR) still need uploading. Requests to the SEC carry `FinAI Research Lab <SEC_CONTACT_EMAIL>` as the User-Agent, as the SEC asks; `SEC_USER_AGENT` overrides the whole string.

| Tab | What it shows | Source |
|---|---|---|
| Overview | Price, company data, AI analyst, outlook (unchanged) | Yahoo Finance, SEC XBRL |
| Valuation | DCF walk from free cash flow to value per share, WACC build-up, sensitivity, market multiples, Monte Carlo DCF | `POST /api/valuation/workstation` |
| Financials & health | Financial health checklist (liquidity, debt level and trend, debt and interest cover, cash runway) with balance-sheet charts; "where the money goes" income flow chart; five fiscal years of statements and ratios | `GET /api/financials/{symbol}` (SEC XBRL, 10-K figures only; unreported lines show "—", checks without data show "n/a") |
| Dividends | Yield, forward yield, payout and cash payout ratios, growth, raise streak, cuts; per-share history with a run-rate projection; yield vs the S&P 500 (SPY) and a sector SPDR fund matched from the SEC industry code; dividends and buybacks vs free cash flow | `GET /api/dividends/{symbol}` (Yahoo dividend events + SEC XBRL) |
| Management & insiders | Current officers and directors with directly held shares (Forms 3/4/5); 12 months of insider trades with 10b5-1 flags and a monthly buy/sell chart; 5%+ holders from XML Schedules 13D/13G (filed since Dec 2024); optional cited AI assessment of leadership, board and pay from the proxy statement | `GET /api/insiders/{symbol}` (cached 6 h), `POST /api/management/assessment` |
| Forecast | Reported revenue and net income joined to the scenario path | `/api/financials` + `/api/forecast/equity` |
| ESG | Cited Environmental / Social / Governance assessment written only from the filings; no score is produced | `POST /api/esg/analysis` |
| Documents | The filings indexed for the ticker, plus uploads, with links to SEC | `POST /api/filings/fetch`, `GET /api/documents` |

`app/filings.py` picks the latest annual report (10-K, 20-F or 40-F), the latest 10-Q if newer, the latest earnings 8-K (Item 2.02, using its EX-99 press release) and the latest proxy statement (DEF 14A), downloads them under SEC's rate limit and converts the HTML to text (hidden inline-XBRL removed). They are indexed for BM25 search alongside uploads; retrieval only mixes in the requested company's filings. The AI analyst chat fetches them too. Filings for the eight most recently used tickers are kept in memory.


## Copilot, notifications and live charts

- **FinAI Copilot** (sparkle button, or *AI Agents* in the sidebar) opens a chat drawer over any page. It follows the ticker you are working on (or one you type), sends the page you are on and that page's current results with each question (`page`, `page_context` on `POST /api/agent/chat`), and keeps the conversation while you move between pages. Esc closes it.
- **Notifications** (bell): finished AI answers, simulations, valuations, five-year outlooks, ESG assessments, SEC filing downloads, uploads and reports appear with a toast and an unread badge; clicking one opens the page it came from. Optional desktop alerts when the tab is in the background.
- Pages mount on first visit and then stay mounted, so a result that finishes after you navigate away is still there. Changing page scrolls back to the top.
- **Charts**: each chart starts animating when it scrolls into view (or its page opens); lines draw in sequence, the latest point pulses, a crosshair and enlarged hover points follow the pointer, cards rise in and headline numbers count up. Motion is off when the OS asks for reduced motion.
- **Bond Analytics** takes face value, coupon, yield, maturity and coupon frequency (`POST /api/bonds/price`) and plots the exact price/yield curve against the duration-only line, so the convexity gap is visible.

## AI providers and rate limits

OpenRouter's free models allow 20 requests a minute and **50 requests a day per account** (1,000 a day once $10 of credits has been bought). Each analyst answer uses two requests: one to write it and one to check it.

To avoid running out, add a second free provider to `backend/.env`. Groq is recommended (free key, no card: https://console.groq.com/keys):

```
GROQ_API_KEY=your-groq-key
# GROQ_MODEL=openai/gpt-oss-120b
```

`GEMINI_API_KEY` / `GEMINI_MODEL` and `CEREBRAS_API_KEY` / `CEREBRAS_MODEL` work the same way. Restart the backend after editing `.env`.

No OpenRouter key is needed: with only `GEMINI_API_KEY` (or `GROQ_API_KEY`), that provider writes the answers and the setup panel shows it as the main AI. Gemini models from 3.5 onward are sent no temperature (Google has deprecated it) and think at `GEMINI_REASONING_EFFORT=low` by default, because Gemini's thinking counts against the answer's token limit. A provider that replies 500–504 ("high demand") is retried twice, after 3 and 8 seconds.

When a second provider is configured:
- the **evidence check** runs on it, so a different provider and model grade each answer and OpenRouter's daily quota is kept for answers;
- **answers fall over** to it automatically when OpenRouter is rate-limited.

Without one, the check still uses a different OpenRouter model from the one that wrote the answer. If the check cannot run, the answer shows **Not verified** (grey) rather than a score; a real score shows as **Evidence check NN%**.

## M&A due diligence

Pick an acquirer and a target (or one of the hypothetical examples) and press **Run deal analysis**. The page guides you through five steps:

1. **Companies**: any two US-listed tickers.
2. **Deal terms**: premium, share of the price paid in stock (the rest is borrowed), annual pre-tax synergies (blank = 2% of the target's revenue), cost of new debt and tax rate.
3. **Deal analysis** (instant, no AI):
   - offer price, equity value, EV/revenue and P/E paid;
   - year-one EPS accretion/dilution with a step-by-step bridge;
   - breakeven synergies and a synergies chart;
   - a premium × stock-mix sensitivity grid;
   - five-year financial diligence for both companies from SEC 10-K data (growth, margins, cash conversion, net debt), with plain-language findings.
4. **AI diligence memo**: reads the target's (and acquirer's) latest SEC filings, plus any documents you add, and writes a memo with every claim linked to the exact passage. It covers deal summary, financial, commercial and risk diligence, red flags and questions for management.
5. **PDF**: everything above, with a sources appendix.

Endpoints: `POST /api/mna/analysis`, `POST /api/mna/diligence`, and `POST /api/reports/equity` with `"kind": "mna"`.

## Overview page and search

- **Overview** (home):
  - A company box to start research. It autocompletes from SEC's list of about 10,000 listed companies.
  - Real market tiles: S&P 500, Nasdaq, the US 10-year yield and VIX, each with its day change and a 3-month chart. The data comes from Yahoo and is cached for five minutes.
  - Six "What do you want to find out?" cards, each opening the tool that answers the question.
  - Your recent reports and uploads.
  - A setup check: OpenRouter key, backup AI providers, Yahoo reachable, SEC contact email set.
  
  Endpoint: `GET /api/overview`.
- **Search bar** (⌘K / Ctrl+K or `/`):
  - Finds companies by ticker or name and opens them in AI Equity Research.
  - Finds tools by what they do ("dcf", "monte carlo", "esg", "bond"), including the Equity tabs.
  - Finds your saved reports and uploaded documents.
  
  Use ↑/↓ and Enter to pick a result. Endpoint: `GET /api/search?q=`.

## Reports & documents library

The **Reports** page lists your uploaded documents and every report you have generated, and both survive a backend restart.

- **Uploads are tagged with a company.** Upload on AI Equity Research and the file is tagged with the ticker on screen. On M&A it is tagged with the target. On Reports you choose a ticker, or leave it blank for every company. A tagged file is only searched for that company's questions. Change the tag (or delete the file) from the Reports page.
- **Uploads add to the online data; they don't replace it.** Prices and financial statements always come from Yahoo Finance and SEC XBRL. For the AI's answers, your uploads are searched together with the SEC filings, and the best-matching passages are used. Each answer, ESG assessment and M&A memo says how many passages came from your uploads, or that none matched.
- **Unreadable files are caught.** A PDF with no extractable text (a scan) is rejected with advice to OCR it. A partly scanned PDF is accepted with a warning that shows how many pages are readable.
- **Every generated PDF is saved:** equity research, ESG and M&A. You can download it again or delete it. The 100 most recent are kept.

Endpoints:
- `POST /api/documents/upload`: multipart `file`, optional `symbol`.
- `PATCH /api/documents/{id}`: body `{"symbol": "MSFT"}`, or `""` for every company.
- `DELETE /api/documents/{id}`.
- `GET /api/reports`, `GET /api/reports/{id}`, `DELETE /api/reports/{id}`.

Files are stored in `backend/data/`, which git ignores.

## Data fixes

- **SEC outages are no longer reported as missing data.** `sec_companyfacts` retries SEC up to three times when it is busy (HTTP 403/429/5xx) or times out, then answers `503 "SEC EDGAR did not respond… try again"`; only a genuine SEC 404 (no XBRL data) gives the "upload its annual report" message. Each company's facts file is cached in memory for six hours (16 companies) and parallel requests share one download. The research tabs show a **Try again** button on any failed load and no longer remember failures for the session.

- Trailing-twelve-month cash flow and tax now use four quarters or the last 10-K. Previously a 10-Q's single-quarter figure could be used (Microsoft's FCF showed $18.6B instead of $67B).
- Total debt is long-term debt plus its current portion at the same date. Previously only the current portion was often picked up (e.g. Apple showed $9.9B), which inflated DCF values.
- Companies that report shares by class (e.g. Alphabet) get their share count from net income ÷ diluted EPS.
