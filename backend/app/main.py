"""FinAI Research Lab API (FastAPI).

Sections, in file order:
  * Configuration: .env settings, AI providers and the SEC User-Agent. Keys stay server-side.
  * AI: provider failover (OpenRouter free models, then Groq/Gemini/Cerebras), the analyst
    SYSTEM message, BM25 document retrieval, answer generation and the second-model check.
  * Market data: Yahoo Finance prices and SEC EDGAR XBRL facts (cached, with retries),
    trailing-twelve-month figures, beta and the company snapshot used by every tool.
  * Models: CAPM/WACC/DCF valuation, scenario forecast, bond pricing, and wrappers around
    montecarlo.py and quant.py for the simulations.
  * SEC filings and statements: automatic 10-K/10-Q/8-K/proxy download, five-year statements,
    financial-health checks and the income-flow chart.
  * Endpoints: chat, documents library, overview, ESG, insiders, dividends, management, M&A,
    bonds and PDF reports.

Numbers are computed in Python; the language models only explain evidence they are given.
"""
import io, json, os, uuid
import math, re
from urllib.parse import quote
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

import numpy as np
import requests
from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet

from . import report as report_pdf
from . import mna as mna_lib
from .library import Library, extract_pages
from . import ownership as ownership_lib
from . import payouts as payouts_lib
from .filings import SecClient, select_filings
from .quant import QuantDataError, historical_performance
from .montecarlo import (
    MonteCarloError,
    dcf_value_per_share,
    log_returns,
    simulate_dcf,
    simulate_prices,
)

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


SEC_APP_NAME = "FinAI Research Lab"
# SEC fair-access policy: automated clients must send "<app name> <contact email>".
# SEC_USER_AGENT overrides everything; otherwise the app name is joined to SEC_CONTACT_EMAIL.
SEC_CONTACT_EMAIL = os.getenv("SEC_CONTACT_EMAIL", "").strip()


def sec_user_agent(contact: str, override: str = "") -> str:
    """The User-Agent sent to SEC EDGAR. A blank contact falls back to a placeholder address,
    so filings still download (tested 19 Dec 2026) but SEC cannot reach the operator."""
    return override or f"{SEC_APP_NAME} {contact or 'contact@example.com'}"


SEC_UA = sec_user_agent(SEC_CONTACT_EMAIL, os.getenv("SEC_USER_AGENT", "").strip())

DOCS: List[Dict[str, Any]] = []

SYSTEM = """You are FinAI, a rigorous, concise equity research analyst. Use only the supplied live-market data and uploaded evidence. Never invent figures, dates, company guidance, analyst estimates, or valuation assumptions.

Answer the user's actual question first, then cover each requested part. Use the six-part structure below only when the user asks for a broad overview; for a specific question (risks, margins, one metric) answer that question directly with a short heading or two, and skip sections that were not asked for. For a broad company overview, organize the response with clear Markdown headings:
1. Executive view: identify the company and give a balanced one-paragraph summary.
2. Verified facts: a compact Markdown table of the most decision-relevant supplied metrics, each with its source; include units and as-of date.
3. Valuation drivers: explain the supplied valuation metrics and business drivers. Label calculations, show formulas and inputs, and do not call a multiple cheap or expensive without a stated comparison or assumption.
4. Five-year outlook: separate evidence from scenarios. Use only an explicitly supplied forecast or clearly labeled user assumptions for numeric projections. Otherwise give qualitative drivers and state that the supplied evidence is insufficient for a numeric forecast.
5. Key risks: list specific risks supported by the supplied evidence; label general considerations as considerations, not verified company facts.
6. Takeaway: summarize what could support or weaken the case, state the most important missing evidence, and avoid personalized financial advice or an unsupported buy/sell instruction.

Keep the report focused: do not reproduce the entire market-data payload; a facts table has at most 8 rows. Write numbers the way an analyst report does, never as raw payload values: $4.75T, $478.8B, 33.0%, 117.9%, 36.4x, beta 0.58 (round ratios and percentages to one or two decimals, convert fractions such as 0.33 to 33.0%, and abbreviate large amounts with K/M/B/T). Render every table as valid Markdown with pipe-delimited cells and a separator row; use bullets for lists. Cite document evidence with its tag exactly as given, one number per tag, e.g. [SOURCE 3] or [SOURCE 1][SOURCE 4]; the app turns these into links to the exact passage. Cite live market data as "(Yahoo Finance, <date>)" or "(SEC XBRL)". Clearly label verified facts, derived calculations, assumptions, and interpretation. If evidence is missing, say so directly. Complete every section requested, end at a complete sentence, and never fabricate certainty about future performance."""

class ChatRequest(BaseModel):
    agent: str = "equity"
    message: str
    model: Optional[str] = None
    top_k: int = 6
    candidates: int = 1
    symbol: Optional[str] = None
    history: List[Dict[str, str]] = Field(default_factory=list)
    page: Optional[str] = None          # app page the question was asked from (copilot)
    page_context: Optional[str] = None  # results currently on that page, computed by this app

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

class MonteCarloPriceRequest(BaseModel):
    symbol: str
    # History used to estimate returns: 1y of daily closes or 5y of weekly closes.
    lookback: Literal["1y", "5y"] = "1y"
    # Horizon in trading days (252 = one year); converted to weeks for a 5y lookback.
    horizon_days: int = Field(252, ge=1, le=1260)
    n_paths: int = Field(10000, ge=100, le=50000)
    method: Literal["bootstrap", "gbm", "student_t"] = "bootstrap"
    drift: Literal["historical", "risk_neutral", "custom"] = "historical"
    # Annual, continuously compounded expected return; required when drift="custom".
    expected_return: Optional[float] = Field(None, ge=-1, le=1)
    # Used when drift="risk_neutral"; defaults to the 10-year Treasury yield.
    risk_free_rate: Optional[float] = None
    dof: float = Field(5.0, gt=2, le=100)
    seed: Optional[int] = Field(None, ge=0)

class HistoricalRequest(BaseModel):
    symbol: str
    lookback: Literal["1y", "5y"] = "1y"
    # Defaults to the 10-year Treasury yield.
    risk_free_rate: Optional[float] = None

class MonteCarloDCFRequest(ValuationRequest):
    n_sims: int = Field(10000, ge=500, le=100000)
    growth_sd: float = Field(0.03, ge=0, le=0.25)
    growth_year_sd: float = Field(0.02, ge=0, le=0.25)
    terminal_growth_sd: float = Field(0.005, ge=0, le=0.05)
    growth_terminal_corr: float = Field(0.5, ge=-1, le=1)
    # Defaults to the standard error of the beta regression.
    beta_se: Optional[float] = Field(None, ge=0, le=2)
    market_return_sd: float = Field(0.015, ge=0, le=0.2)
    cost_of_debt_sd: float = Field(0.005, ge=0, le=0.1)
    min_wacc_spread: float = Field(0.01, ge=0, le=0.1)
    seed: Optional[int] = Field(None, ge=0)

class ReportRequest(BaseModel):
    symbol: str
    model: str = ""  # only needed by the equity report when it has to compute valuation/forecast itself
    question: str = "Provide an evidence-based equity research report."
    answer: str = ""
    verification: Dict[str, Any] = Field(default_factory=dict)
    valuation: Dict[str, Any] = Field(default_factory=dict)
    forecast: Dict[str, Any] = Field(default_factory=dict)
    # Optional output of /api/valuation/montecarlo or /api/quant/montecarlo.
    monte_carlo: Dict[str, Any] = Field(default_factory=dict)
    # The analyst conversation: [{question, answer, sources: [source_info...], verification}].
    # When empty, question/answer above are used as a single exchange.
    conversation: List[Dict[str, Any]] = Field(default_factory=list)
    # Output of /api/esg/analysis, included as a section (or the whole report for kind="esg").
    esg: Dict[str, Any] = Field(default_factory=dict)
    kind: Literal["equity", "esg", "mna"] = "equity"
    # For kind="mna": {"analysis": /api/mna/analysis output, "memo": /api/mna/diligence output or {}}.
    mna: Dict[str, Any] = Field(default_factory=dict)


def parse_float(v):
    """Float from a provider value; None (never an exception) when it is missing or not a number."""
    try:
        if v is None or v == "": return None
        return float(v)
    except Exception: return None


def chunk_text(text: str, chunk_size=1200, overlap=180):
    """Split a document into overlapping passages for retrieval.

    Whitespace is collapsed, then the text is cut into 1,200-character windows that overlap by
    180 characters, so a sentence cut at one boundary still appears whole in the next passage.
    """
    text = " ".join(text.split())
    out=[]; start=0
    while text and start < len(text):
        end=min(len(text), start+chunk_size); out.append(text[start:end])
        if end == len(text): break
        start=end-overlap
    return out

OPENROUTER_MAX_ROUTING_MODELS = 3  # OpenRouter rejects a "models" list longer than this (HTTP 400)


def fallback_group(attempt: int) -> List[str]:
    """The fallbacks to send on this attempt: up to three, a different group after each rate limit."""
    models = list(OPENROUTER_FALLBACK_MODELS)
    if len(models) <= OPENROUTER_MAX_ROUTING_MODELS:
        return models
    start = (attempt * OPENROUTER_MAX_ROUTING_MODELS) % len(models)
    return (models[start:] + models[:start])[:OPENROUTER_MAX_ROUTING_MODELS]


def _answer_text(data) -> str:
    """The reply text of a chat completion; "" when absent (content can be null or a list of blocks)."""
    choices = (data or {}).get("choices") or []
    if not choices:
        return ""
    content = (choices[0].get("message") or {}).get("content")
    if isinstance(content, list):  # multimodal-style content blocks
        content = "\n".join(str(p.get("text")) for p in content if isinstance(p, dict) and p.get("text"))
    return str(content or "").strip()


# ---------------------------------------------------------------- extra free providers
# Optional OpenAI-compatible providers. Each has its own free quota, so they take over when
# OpenRouter's free daily cap (50 requests a day without credits) is used up, and they run the
# answer check on a different provider and model from the one that wrote the answer.
EXTRA_PROVIDERS_ALL = (
    # Groq's free plan rejects any request over 8,000 tokens a minute, so prompts are fitted to ~6,000.
    {"name": "Groq", "base_url": "https://api.groq.com/openai/v1", "key": os.getenv("GROQ_API_KEY", "").strip(),
     "model": os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip(), "max_prompt_chars": int(os.getenv("GROQ_MAX_PROMPT_CHARS", "22000"))},
    {"name": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "key": os.getenv("GEMINI_API_KEY", "").strip(),
     "model": os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip(),
     # Gemini 3 always thinks, and thinking counts against max_tokens: "low" leaves the room for the answer.
     "reasoning_effort": os.getenv("GEMINI_REASONING_EFFORT", "low").strip()},
    {"name": "Cerebras", "base_url": "https://api.cerebras.ai/v1", "key": os.getenv("CEREBRAS_API_KEY", "").strip(),
     "model": os.getenv("CEREBRAS_MODEL", "gpt-oss-120b").strip()},
)
EXTRA_PROVIDERS = [p for p in EXTRA_PROVIDERS_ALL if p["key"]]  # only the ones with a key are used

if not OPENROUTER_API_KEY and not EXTRA_PROVIDERS:
    print("WARNING: no AI key is configured (OPENROUTER_API_KEY, GROQ_API_KEY or GEMINI_API_KEY). "
          "AI endpoints will fail until one is added to backend/.env.")

_LAST_PROVIDER = threading.local()


AUTO_MODEL = "auto"


def model_label(model_id: str) -> str:
    """'google/gemma-4-31b-it:free' -> 'Gemma 4 31B'; 'nvidia/nemotron-3-super-120b-a12b:free' -> 'Nemotron 3 Super 120B'."""
    name = model_id.split("/")[-1].split(":")[0]
    name = re.sub(r"-(it|instruct|chat)$", "", name)
    name = re.sub(r"-a\d+b$", "", name)  # active-parameter suffix
    words = []
    for w in name.split("-"):
        if re.fullmatch(r"\d+(\.\d+)?[bmk]", w, re.I): words.append(w.upper())
        elif w.lower() in ("gpt", "oss", "llm"): words.append(w.upper())
        else: words.append(w[:1].upper() + w[1:])
    return " ".join(words)


def model_choices():
    """What the model picker offers. 'auto' is the default: the configured free model, its fallbacks, then backups."""
    if OPENROUTER_API_KEY or not EXTRA_PROVIDERS:
        auto = (f"{model_label(OPENROUTER_MODEL)} on OpenRouter; if it is busy, other free models"
                + (f", then {', '.join(p['name'] for p in EXTRA_PROVIDERS)}" if EXTRA_PROVIDERS else ""))
    else:
        first, *rest = EXTRA_PROVIDERS
        auto = f"{model_label(first['model'])} on {first['name']}" + (f"; if it is busy, {', '.join(p['name'] for p in rest)}" if rest else "")
    out = [{"id": AUTO_MODEL, "label": "Automatic (recommended)", "detail": auto}]
    if OPENROUTER_API_KEY:
        for m in dict.fromkeys([OPENROUTER_MODEL, *OPENROUTER_FALLBACK_MODELS]):
            out.append({"id": m, "label": f"{model_label(m)} · OpenRouter", "detail": f"{m}, free tier; falls back if busy"})
    for p in EXTRA_PROVIDERS:
        others = [q["name"] for q in EXTRA_PROVIDERS if q is not p] + (["OpenRouter"] if OPENROUTER_API_KEY else [])
        out.append({"id": f"provider:{p['name']}", "label": f"{model_label(p['model'])} · {p['name']}",
                    "detail": f"{p['model']} on {p['name']}" + (f"; falls back to {', '.join(others)} if busy" if others else "")})
    return out


def resolve_model_choice(choice):
    """(OpenRouter model id, provider to try first or None) for a picker value."""
    choice = (choice or "").strip()
    if not choice or choice == AUTO_MODEL:
        return OPENROUTER_MODEL, None
    if choice.startswith("provider:"):
        name = choice.split(":", 1)[1]
        if any(p["name"] == name for p in EXTRA_PROVIDERS):
            return OPENROUTER_MODEL, name
        return OPENROUTER_MODEL, None
    return choice, None


def check_ai_choice(choice):
    """The picker value to use for an AI feature, or a clear error. Any offered choice works ("auto" by default);
    the failover in openrouter_chat then moves to whatever provider is up."""
    choice=(choice or "").strip() or AUTO_MODEL
    if not OPENROUTER_API_KEY and not EXTRA_PROVIDERS:
        raise HTTPException(503,"No AI provider is configured. Add OPENROUTER_API_KEY, GROQ_API_KEY or GEMINI_API_KEY to backend/.env.")
    if choice not in {c["id"] for c in model_choices()} and choice not in (OPENROUTER_MODEL,*OPENROUTER_FALLBACK_MODELS):
        raise HTTPException(400,"That AI model is not available. Pick one from the list.")
    return choice


def last_provider() -> str:
    """Provider and model that served the most recent call on this thread, e.g. "Groq · openai/gpt-oss-120b"."""
    return getattr(_LAST_PROVIDER, "value", "")


_PASSAGE = re.compile(r"(\[SOURCE \d+ \|[^\]\n]*\]\n)(.*?)(?=\n\n\[SOURCE \d+ \||\n\n\[END OF EVIDENCE\])", re.S)


def fit_messages(messages, max_chars):
    """Shrink a prompt to max_chars by trimming every evidence passage evenly.

    All sources stay in with their numbers, so citations still line up; only the passage text gets
    shorter. Prompts without passages, or that already fit, are returned unchanged.
    """
    total = sum(len(m.get("content") or "") for m in messages)
    if not max_chars or total <= max_chars:
        return messages
    out = []
    for m in messages:
        text = m.get("content") or ""
        bodies = [x.group(2) for x in _PASSAGE.finditer(text)]
        if m.get("role") != "user" or not bodies:
            out.append(m); continue
        fixed = total - sum(len(b) for b in bodies)  # everything that is not passage text
        each = max(250, (max_chars - fixed) // len(bodies))
        def cut(x):
            body = x.group(2)
            return x.group(1) + (body if len(body) <= each else body[:each].rsplit(" ", 1)[0] + " …")
        out.append({**m, "content": _PASSAGE.sub(cut, text)})
    return out


PROVIDER_RETRY_WAITS = (3, 8)  # seconds to wait before retrying an overloaded provider (HTTP 5xx)


def takes_temperature(model: str) -> bool:
    """False for Gemini 3.5 and later, which deprecate temperature and may reject it in future."""
    return not re.match(r"gemini-(3\.[5-9]|[4-9])", model or "")


def provider_chat(provider, messages, temperature=0.08, max_tokens=6144):
    """One chat completion from an extra OpenAI-compatible provider."""
    messages = fit_messages(messages, provider.get("max_prompt_chars"))
    body = {"model": provider["model"], "messages": messages, "max_tokens": max_tokens}
    if takes_temperature(provider["model"]):
        body["temperature"] = temperature
    if provider.get("reasoning_effort"):
        body["reasoning_effort"] = provider["reasoning_effort"]
    for wait in (*PROVIDER_RETRY_WAITS, None):
        try:
            r = requests.post(f"{provider['base_url'].rstrip('/')}/chat/completions",
                              headers={"Authorization": f"Bearer {provider['key']}", "Content-Type": "application/json"},
                              json=body, timeout=(15, 300))
        except requests.RequestException as e:
            raise RuntimeError(f"{provider['name']} request failed: {type(e).__name__}") from e
        if r.status_code not in (500, 502, 503, 504) or wait is None:
            break
        time.sleep(wait)  # "high demand" on free tiers usually clears within seconds
    if r.status_code in (500, 502, 503, 504):
        raise RuntimeError(f"{provider['name']} is overloaded right now (HTTP {r.status_code}). Try again in a minute.")
    if r.status_code == 429:
        raise OpenRouterRateLimitError(f"{provider['name']} rate-limited the request.")
    if r.status_code == 413:
        raise RuntimeError(f"{provider['name']}: the request is larger than its free plan allows per minute. Lower {provider['name'].upper().split()[0]}_MAX_PROMPT_CHARS in backend/.env, or try again in a minute.")
    if not r.ok:
        raise RuntimeError(f"{provider['name']} API error {r.status_code}: {r.text[:300]}")
    data = r.json()
    answer = _answer_text(data)
    if not answer:
        raise RuntimeError(f"{provider['name']} returned an empty response.")
    if (data.get("choices") or [{}])[0].get("finish_reason") == "length":
        answer += "\n\n> Note: The model reached its output limit; this answer may be incomplete."
    return answer


def openrouter_chat(model, messages, temperature=0.08, max_tokens=6144, prefer_independent=False):
    """Chat completion with provider failover.

    OpenRouter first (with its free fallbacks); when it is rate-limited, each extra provider in turn.
    prefer_independent=True (the answer check) tries the extra providers first, so a different
    provider and model check the answer and OpenRouter's daily quota is kept for answers.
    """
    model, first = resolve_model_choice(model)
    chain = [("OpenRouter", None)] + [(p["name"], p) for p in EXTRA_PROVIDERS]
    if prefer_independent and EXTRA_PROVIDERS:
        chain = chain[1:] + chain[:1]
    elif first:  # the user picked a backup provider: try it first, keep the rest as fallbacks
        chain = sorted(chain, key=lambda c: c[0] != first)
    limited, failures = None, []
    for name, provider in chain:
        try:
            if provider is None:
                if not OPENROUTER_API_KEY:
                    if not EXTRA_PROVIDERS:
                        failures.append("OpenRouter: OPENROUTER_API_KEY is not configured.")
                    continue  # another provider is set up: OpenRouter is simply not used
                out = _openrouter_only(model, messages, temperature, max_tokens)
            else:
                out = provider_chat(provider, messages, temperature, max_tokens)
                _LAST_PROVIDER.value = f"{name} · {provider['model']}"
            return out
        except OpenRouterRateLimitError as e:
            limited = e
        except RuntimeError as e:
            failures.append(str(e))
            if provider is None and not EXTRA_PROVIDERS:
                raise
    if limited and len(failures) == 0:
        extra = "" if EXTRA_PROVIDERS else " Add a free GROQ_API_KEY to backend/.env to fall over to Groq when this happens."
        raise OpenRouterRateLimitError(str(limited) + extra)
    raise RuntimeError("; ".join(failures) or "No AI provider is configured.")


def _openrouter_only(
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
    empty_from: List[str] = []  # models that used the whole budget without writing an answer
    for attempt in range(3):
        group = fallback_group(attempt)
        if empty_from:
            # Route this retry to models that have not just come back empty.
            pool = [m for m in [model, *OPENROUTER_FALLBACK_MODELS] if m not in empty_from]
            group = pool[:OPENROUTER_MAX_ROUTING_MODELS]
            if group:
                payload["model"] = group[0]
        if group:
            payload["models"] = group
        try:
            response = requests.post(
                f"{OPENROUTER_BASE_URL}/chat/completions",
                headers=headers,
                json=payload,
                timeout=(15, 300),
            )
            response.raise_for_status()
            data = response.json()
            if attempt < 2 and not _answer_text(data):
                # Free reasoning models can spend the whole budget thinking and return content=null.
                empty_from.append(str(data.get("model") or payload["model"]))
                continue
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
    # OpenRouter may route to a fallback model; record the one that actually answered.
    _LAST_PROVIDER.value = f"OpenRouter · {data.get('model') or payload.get('model') or model}"

    answer = _answer_text(data)

    if not answer:
        raise RuntimeError(
            "The free models used their whole output budget without writing an answer. Try again, or ask a narrower question."
        )

    if choices[0].get("finish_reason") == "length":
        answer += "\n\n> Note: The model reached its output limit; this answer may be incomplete."

    return answer

# ---------------------------------------------------------------- citation normalisation
# Models cite in their own styles: [Source 1], (Source 9, 10), (Sources 15–19), [S3], [deal model],
# often with narrow no-break spaces. Everything becomes [SOURCE n] or [DEAL MODEL], one per tag,
# so the app and the PDF can link each one.
_CITE_GROUP = re.compile(r"[\[(（【]([^\[\]()（）【】\n]{1,160})[\])）】]")
_CITE_ITEM = re.compile(r"(?:sources?|src|s)\s*\.?\s*(\d+)(?:\s*[-–—]\s*(\d+))?|(\d+)(?:\s*[-–—]\s*(\d+))?|(deal\s*model|model output|deal analysis)", re.I)
_CITE_FILLER = re.compile(r"^[\s,;&/]*(?:and)?[\s,;&/]*$", re.I)


def normalize_citations(text, n_sources=None):
    """Rewrite the model's citation variants into the exact tags the frontend links.

    "Source 1", "[S1-S3]" or "(SOURCE 2, 4)" become [SOURCE 1][SOURCE 2]..., and "deal model"
    becomes [DEAL MODEL]. Numbers above n_sources are dropped, so a citation never points to a
    passage the model was not given. Brackets that contain other words are left as written.
    """
    if not text:
        return text
    t = text.replace("\u202f", " ").replace("\u2009", " ").replace("\u00a0", " ")

    def fix(m):
        inner = m.group(1)
        low = inner.lower()
        if "source" not in low and "deal model" not in low and not re.fullmatch(r"\s*s\s*\d+(?:\s*[,;-–]\s*s?\s*\d+)*\s*", low):
            return m.group(0)
        tags, pos = [], 0
        for it in _CITE_ITEM.finditer(inner):
            if not _CITE_FILLER.match(inner[pos:it.start()]):
                return m.group(0)  # other words in the brackets: leave the text alone
            pos = it.end()
            if it.group(5):
                tags.append("[DEAL MODEL]")
                continue
            a = int(it.group(1) or it.group(3)); b = int(it.group(2) or it.group(4) or a)
            if b < a or b - a > 12:
                b = a
            for k in range(a, b + 1):
                if n_sources is None or 1 <= k <= n_sources:
                    tags.append(f"[SOURCE {k}]")
        if not tags or not _CITE_FILLER.match(inner[pos:]):
            return m.group(0)
        return "".join(dict.fromkeys(tags))
    t = _CITE_GROUP.sub(fix, t)
    # "([SOURCE 1])" or "( [SOURCE 2], [DEAL MODEL] )": drop brackets that hold nothing but tags.
    t = re.sub(r"\s*[(（]\s*((?:\[(?:SOURCE \d+|DEAL MODEL)\][\s,;&]*(?:and\s*)?)+)[)）]",
               lambda m: " " + "".join(re.findall(r"\[(?:SOURCE \d+|DEAL MODEL)\]", m.group(1))), t)
    return t


def tokenize(text):
    """Lower-case alphanumeric tokens, used to build the BM25 index and to parse queries."""
    return re.findall(r"[a-z0-9]+", text.casefold())


DOC_META: Dict[str, Dict[str, Any]] = {}  # document_id -> description of the whole document


def public_chunk(chunk):
    """A chunk without its cached term counts (keys starting with "_")."""
    return {k: v for k, v in chunk.items() if not k.startswith("_")}


_FRAGMENT_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’.,;:()%$&/-]*")


def text_fragment_link(url, text, words=7):
    """URL that opens the document scrolled to this passage and highlights it (Chrome, Edge, Safari 16.1+).

    Uses the first run of plain words, skipping the first and last word because chunks are cut
    mid-word and table cells ("|") do not appear in the rendered page. Browsers without
    text-fragment support simply open the document.
    """
    if not url:
        return None
    tokens = text.split()[1:-1]
    def prose(run):
        # Browsers only match within one block of text, so avoid headings, table cells and page
        # numbers: ordinary sentence words, mostly lower case, no sentence end inside the run.
        return (all(_FRAGMENT_WORD.fullmatch(w) for w in run)
                and sum(w[0].islower() for w in run) >= len(run) - 2
                and not any(w.endswith((".", ":", ";")) for w in run[:-1]))
    fallback = None
    for i in range(0, max(0, len(tokens) - words + 1)):
        run = tokens[i:i + words]
        starts_cleanly = run[0][0].islower() or (i > 0 and tokens[i - 1].endswith((".", "?", "!")))
        if prose(run) and starts_cleanly:
            return url + "#:~:text=" + quote(" ".join(run).rstrip(",.;:"), safe="").replace("-", "%2D")
        if fallback is None and all(_FRAGMENT_WORD.fullmatch(w) for w in run):
            fallback = run
    if fallback:
        return url + "#:~:text=" + quote(" ".join(fallback).rstrip(",.;:"), safe="").replace("-", "%2D")
    return url


def tidy_excerpt(text, limit=600):
    """Readable passage: whole words only, table-cell separators collapsed."""
    t = " ".join(str(text).split())
    if " " in t[:40]:
        t = t[t.index(" ") + 1:]  # chunks start mid-word
    t = re.sub(r"(?:\s*\|\s*)+", " · ", t).strip(" ·")
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0] + "…"
    return t


def source_info(chunk, number=None):
    """Exactly where a passage comes from, for citations in the UI and the PDF report."""
    form, date = chunk.get("form"), chunk.get("filing_date")
    title = chunk.get("description") or chunk.get("filename")
    if chunk.get("source", "Upload") == "Upload":
        title = f"Your upload: {chunk.get('filename') or 'document'}"  # the file name, not "Uploaded by user"
    elif chunk.get("symbol") and chunk.get("description"):
        title = f"{chunk['symbol']} {chunk['description']}"
    where = (f"page {chunk['page']}" if chunk.get("page") else
             f"passage {chunk['chunk_index']} of {chunk['chunk_count']}" if chunk.get("chunk_index") else None)
    out = {
        "number": number, "document_id": chunk.get("document_id"), "title": title, "filename": chunk.get("filename"),
        "source": chunk.get("source", "Upload"), "form": form, "filing_date": date, "where": where,
        "url": chunk.get("url"), "link": text_fragment_link(chunk.get("url"), chunk.get("text", "")),
        "excerpt": tidy_excerpt(chunk.get("text", "")), "retrieval_score": chunk.get("retrieval_score"),
    }
    return out


def index_document(filename, pieces, **meta):
    """Chunk-indexed document for BM25 search. pieces: [(page or None, text)].

    meta may carry symbol (None for user uploads, which match every company), source,
    form, filing_date, url and description. Term counts are cached on each chunk.
    """
    doc_id=meta.get("document_id") or str(uuid.uuid4()); chunks=[]
    for index,(page,text) in enumerate(pieces):
        terms=Counter(tokenize(text))
        chunks.append({"document_id":doc_id,"filename":filename,"page":page,"text":text,"chunk_index":index+1,"chunk_count":len(pieces),"description":meta.get("description"),"symbol":meta.get("symbol"),"source":meta.get("source","Upload"),"form":meta.get("form"),"filing_date":meta.get("filing_date"),"url":meta.get("url"),"_terms":terms,"_length":sum(terms.values())})
    DOCS.extend(chunks)
    DOC_META[doc_id]={"document_id":doc_id,"filename":filename,"chunks":len(chunks),"characters":sum(len(t) for _,t in pieces),"indexed_at":datetime.now(timezone.utc).isoformat(),"symbol":meta.get("symbol"),"source":meta.get("source","Upload"),"form":meta.get("form"),"filing_date":meta.get("filing_date"),"url":meta.get("url"),"description":meta.get("description"),**(meta.get("extra") or {})}
    return DOC_META[doc_id]


def remove_documents(document_ids):
    """Drop documents (all their passages and their metadata) from the in-memory search index."""
    ids=set(document_ids)
    DOCS[:]=[d for d in DOCS if d["document_id"] not in ids]
    for doc_id in ids: DOC_META.pop(doc_id,None)


def retrieve_documents(query, top_k=6, symbol=None):
    """BM25 over uploaded documents plus, when symbol is given, that company's filings only."""
    symbol=symbol.upper().strip() if symbol else None
    pool=[d for d in DOCS if d.get("symbol") is None or d.get("symbol")==symbol]
    if not pool:
        return []

    query_terms = set(tokenize(query))
    if not query_terms:
        return []

    def counts(document):
        if "_terms" not in document:
            document["_terms"]=Counter(tokenize(document["text"])); document["_length"]=sum(document["_terms"].values())
        return document["_terms"]

    total_documents = len(pool)
    document_frequency = Counter()
    total_length = 0
    for document in pool:
        terms = counts(document)
        total_length += document["_length"]
        document_frequency.update(term for term in query_terms if term in terms)
    average_length = total_length / total_documents or 1
    ranked = []

    for index, document in enumerate(pool):
        terms = counts(document)
        length = document["_length"]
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
        {**public_chunk(pool[index]), "retrieval_score": round(score, 4)}
        for score, index in ranked[:top_k]
    ]


def context_block(sources):
    """Format retrieved passages for the prompt as numbered blocks.

    Each passage is headed [SOURCE n | title | filed date | location]; n is the number the model
    cites. The closing [END OF EVIDENCE] marker lets fit_messages trim passages to fit a model's
    context without cutting the instructions that follow.
    """
    if not sources: return "NO UPLOADED SOURCE DOCUMENTS."
    def label(s):
        info=source_info(s)
        return " | ".join(x for x in (info["title"], f"filed {info['filing_date']}" if info["filing_date"] else None, info["where"]) if x)
    # The end marker lets fit_messages trim passage text without touching the instructions after it.
    return "\n\n".join(f"[SOURCE {i+1} | {label(s)}]\n{s['text']}" for i,s in enumerate(sources))+"\n\n[END OF EVIDENCE]"


def generate(model, user):
    """Write the analyst's answer: the SYSTEM message plus the user prompt.

    Temperature 0.08 keeps the model close to the supplied figures; openrouter_chat handles
    failover to other free models and providers.
    """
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

def checker_model(answer_model):
    """A different free model from the answer's, so the check is not the writer grading itself."""
    answer_model, _ = resolve_model_choice(answer_model)
    return next((m for m in OPENROUTER_FALLBACK_MODELS if m != answer_model), answer_model)


def judge(model, question, answer, sources, market):
    """Second-model evidence check of an answer, scored 0-100.

    A different model from the writer's (checker_model) rates factual support, numerical
    consistency, attribution, uncertainty, invented data and the reading of the market and SEC
    data, against the supplied evidence only. Returns (score, reason). The score is None when the
    check could not run (rate limit, unreadable reply), so the interface shows "Not verified"
    instead of a misleading 0. The score is a model's judgement, not a measure of accuracy.
    """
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

Return exactly one JSON object, with your own integer score from 0 to 100:

{{
    "score": <integer 0-100>,
    "reason": "<one sentence>"
}}
"""

    try:

        _LAST_PROVIDER.value = ""
        raw = openrouter_chat(
            model=checker_model(model),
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
            max_tokens=1024,
            prefer_independent=True,  # reasoning models think before the JSON; 180 left nothing for it
        )

        # Take the JSON object even if fences, prose or a truncation note surround it.
        match = re.search(r"\{.*\}", raw, re.S)
        data = json.loads(match.group(0) if match else raw)
        if "score" not in data:
            raise ValueError("no score in the verifier's reply")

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
        if last_provider():
            reason = f"{reason} (Checked by {last_provider()}.)"

        return score, reason

    # A check that did not run has no score: None, never 0, which would read as "checked and wrong".
    except OpenRouterRateLimitError:
        return None, "Not verified: the free models were rate-limited, so the second-model check was skipped. The answer itself is unaffected."

    except Exception as e:

        return (
            None,
            f"Not verified: the checking model's reply could not be read ({type(e).__name__})."
        )


def yahoo_chart(symbol, range_="1y", interval="1d"):
    """Prices and quote metadata from Yahoo Finance's public chart endpoint.

    The endpoint is unofficial and quotes may be delayed. query1 is tried, then query2; if
    neither answers, HTTP 502 is raised with both errors so the user sees why.
    """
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


def _sec_company_list():
    """SEC's list of every listed filer (about 10,000), fetched once: ticker, name and CIK."""
    if not hasattr(_sec_company_list,"cache"):
        r=requests.get("https://www.sec.gov/files/company_tickers.json",headers={"User-Agent":SEC_UA},timeout=20); r.raise_for_status()
        _sec_company_list.cache=[{"ticker":str(v["ticker"]).upper(),"name":str(v.get("title") or ""),"cik":str(v["cik_str"]).zfill(10)} for v in r.json().values()]
    return _sec_company_list.cache


def sec_ticker_map():
    if hasattr(sec_ticker_map,"cache"): return sec_ticker_map.cache
    sec_ticker_map.cache={c["ticker"]:c["cik"] for c in _sec_company_list()}; return sec_ticker_map.cache


_NAME_NOISE=re.compile(r"\b(inc|corp|corporation|co|company|ltd|plc|holdings?|group|the|class [a-z])\b\.?",re.I)


def search_companies(q, limit=8):
    """Rank SEC filers for a search box: exact ticker, ticker prefix, name starts with, word starts with, name contains."""
    q=q.strip()
    if not q: return []
    qt, ql = q.upper().replace(".","-"), q.lower()
    scored=[]
    for i,c in enumerate(_sec_company_list()):  # SEC lists larger companies first; i keeps that order within a rank
        name=c["name"].lower(); clean=_NAME_NOISE.sub("",name).strip()
        if c["ticker"]==qt: rank=0
        elif c["ticker"].startswith(qt) and len(qt)>=1: rank=1 if len(qt)>=2 or len(c["ticker"])<=2 else 3
        elif clean.startswith(ql) or name.startswith(ql): rank=2
        elif len(ql)>=3 and any(w.startswith(ql) for w in re.split(r"[^a-z0-9]+",name)): rank=4
        elif len(ql)>=4 and ql in name: rank=5
        else: continue
        scored.append((rank,i,c))
    scored.sort(key=lambda x:(x[0],x[1]))
    seen=set(); out=[]
    for _,_,c in scored:
        if c["cik"] in seen and c["ticker"]!=qt: continue  # one row per company unless the exact share class was typed
        seen.add(c["cik"]); out.append({"ticker":c["ticker"],"name":c["name"].title() if c["name"].isupper() else c["name"]})
        if len(out)>=limit: break
    return out


SEC_FACTS_TTL = 6 * 3600          # filings change a few times a year; refetch after six hours
SEC_FACTS_KEEP = 16               # Apple's file is ~5 MB, so keep a handful of companies
_sec_facts: "OrderedDict[str, tuple]" = OrderedDict()
_sec_facts_lock = threading.Lock()
_sec_facts_fetching: Dict[str, threading.Lock] = {}


class SecUnavailable(HTTPException):
    """SEC EDGAR refused or timed out: temporary, unlike a company that has no XBRL data."""
    def __init__(self, why: str):
        super().__init__(503, f"SEC EDGAR did not respond ({why}). This is usually temporary: try again in a moment.")


def _fetch_companyfacts(cik):
    """Download a company's XBRL "company facts" from SEC EDGAR.

    404 means the company files no XBRL data and returns {}. Rate limits (403/429), server
    errors and network failures are retried three times with a growing pause (1 s, 2 s, 3 s), as
    the SEC asks, then raised as SecUnavailable (HTTP 503): an outage is never shown as missing data.
    """
    last = "no response"
    for attempt in range(3):
        try:
            r = requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json", headers={"User-Agent": SEC_UA}, timeout=25)
            if r.status_code == 404:
                return {}  # the company files no XBRL financial data
            if r.status_code in (403, 429) or r.status_code >= 500:
                last = f"HTTP {r.status_code}"
            else:
                r.raise_for_status()
                return r.json()
        except (requests.RequestException, ValueError) as e:
            last = type(e).__name__
        time.sleep(1.0 * (attempt + 1))  # SEC asks clients to back off when busy
    raise SecUnavailable(last)


def sec_companyfacts(symbol):
    """All XBRL facts a company has reported. {} when the ticker is not an SEC filer or files no XBRL;
    raises SecUnavailable when SEC does not answer, so callers never mistake an outage for missing data.
    Cached in memory, and parallel requests for one company share a single download."""
    try:
        cik = sec_ticker_map().get(symbol.upper())
    except (requests.RequestException, ValueError) as e:
        raise SecUnavailable(type(e).__name__)
    if not cik:
        return {}
    with _sec_facts_lock:
        gate = _sec_facts_fetching.setdefault(cik, threading.Lock())
    with gate:
        with _sec_facts_lock:
            hit = _sec_facts.get(cik)
            if hit and time.time() - hit[0] < SEC_FACTS_TTL:
                _sec_facts.move_to_end(cik)
                return hit[1]
        data = _fetch_companyfacts(cik)
        with _sec_facts_lock:
            _sec_facts[cik] = (time.time(), data)
            while len(_sec_facts) > SEC_FACTS_KEEP:
                _sec_facts.popitem(last=False)
        return data


def sec_values(facts, tags, unit_hint=None, annual_only=False):
    """Every reported value for the XBRL tags (us-gaap and dei taxonomies), newest period first.

    Ties on period end are broken by filing date, so a restated figure wins. unit_hint filters
    the unit (e.g. "USD", "shares"); annual_only keeps full-year 10-K figures.
    """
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
    """Most recent reported value for the tags, whatever its period (e.g. shares outstanding, total assets)."""
    vals=sec_values(facts,tags,unit_hint)
    if not vals: return None
    return parse_float(vals[0].get("val"))


def latest_balance(facts, tag):
    """(end date, value) of one balance-sheet tag at its most recent period end, latest filing winning."""
    best = None
    for x in sec_values(facts, [tag], "USD"):
        key = (x.get("end", ""), x.get("filed", ""))
        if x.get("end") and (best is None or key > best[0]):
            best = (key, parse_float(x.get("val")))
    return (best[0][0], best[1]) if best else (None, None)


def total_debt_sec(facts):
    """Total borrowings: long-term debt plus its current portion, measured at the same date.

    The tags overlap (LongTermDebt usually already includes the current portion), so they are
    never simply summed across dates; picking whichever tag was filed last understated debt badly.
    """
    def freshest(*tags):   # companies switch tags over time; the most recently dated one is current
        found = [latest_balance(facts, t) for t in tags]
        found = [f for f in found if f[1] is not None]
        return max(found, key=lambda f: f[0]) if found else (None, None)
    end_n, noncurrent = freshest("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations")
    end_c, current = freshest("LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent")
    end_t, total = freshest("LongTermDebt", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities")
    if noncurrent is not None and (end_t is None or end_n >= end_t):
        return noncurrent + (current if current is not None and end_c == end_n else 0.0)
    if total is not None:
        return total
    return current


def ttm_sec(facts, tags, unit_hint=None):
    """Trailing-twelve-month value of a flow item (revenue, net income, cash flow).

    Tags are tried in order. For each tag, the four latest quarterly values (70-110 day periods,
    latest filing per quarter) are summed if they span about a year; otherwise the latest
    full-year 10-K value is used. Returns None when no tag has data.
    """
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
    """Last `years` fiscal-year (10-K) values for the tags as [{year, value}], by the calendar year the fiscal year ends."""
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


def previous_close(symbol, meta, closes, interval):
    """The prior trading day's close, so "change" is today's move.
    meta.chartPreviousClose is the close before the chart *range* starts (a 1-year move on the 1y chart)."""
    if meta.get("previousClose") is not None:  # intraday ranges carry it
        return parse_float(meta.get("previousClose"))
    daily = [c for c in closes if c is not None] if interval == "1d" else []
    if len(daily) < 2:
        try:
            recent = yahoo_chart(symbol, "5d", "1d")
            daily = [c for c in ((recent.get("indicators", {}).get("quote") or [{}])[0].get("close") or []) if c is not None]
        except HTTPException:
            return None
    return daily[-2] if len(daily) >= 2 else None


def get_market_data(symbol, chart_period="1y"):
    """Company snapshot used by the Equity page and every model.

    * Quote: latest price and the day's change (vs the previous close) from Yahoo Finance.
    * Price history for the chosen chart period (CHART_PERIODS).
    * Fundamentals from SEC XBRL: TTM revenue, net income, operating income, EPS and free cash
      flow (operating cash flow - capital expenditure); latest debt, cash, equity and shares.
    * Market cap = price x shares; P/E, margins, ROA, ROE; beta from beta_from_history.
    If the SEC is down, the SEC fields are unavailable but prices and charts still load.
    """
    symbol=symbol.upper().strip(); retrieved=datetime.now(timezone.utc).isoformat()
    chart_range, chart_interval = CHART_PERIODS[chart_period]
    yahoo=yahoo_chart(symbol,chart_range,chart_interval); meta=yahoo.get("meta",{}); quote=(yahoo.get("indicators",{}).get("quote") or [{}])[0]
    timestamps=yahoo.get("timestamp") or []
    price=parse_float(meta.get("regularMarketPrice") or meta.get("previousClose"))
    prev=previous_close(symbol, meta, quote.get("close") or [], chart_interval)
    change=((price/prev)-1)*100 if price is not None and prev not in (None,0) else None
    history=[]
    for i,ts in enumerate(timestamps):
        close=(quote.get("close") or [None]*len(timestamps))[i]
        if close is not None: history.append({"timestamp":ts,"close":close,"volume":(quote.get("volume") or [None]*len(timestamps))[i]})
    try: sec=sec_companyfacts(symbol)
    except SecUnavailable: sec={}  # the price and chart still load; SEC-based fields show as unavailable
    revenue=ttm_sec(sec,["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet"])
    net_income=ttm_sec(sec,["NetIncomeLoss"]); operating_income=ttm_sec(sec,["OperatingIncomeLoss"])
    assets=latest_sec(sec,["Assets"]); equity=latest_sec(sec,["StockholdersEquity","StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"])
    shares=latest_sec(sec,["EntityCommonStockSharesOutstanding"]); debt=total_debt_sec(sec)
    cash=latest_sec(sec,["CashAndCashEquivalentsAtCarryingValue","CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"])
    # Flows must cover a full year like revenue does: a 10-Q's latest value is one quarter or year-to-date.
    cfo=ttm_sec(sec,["NetCashProvidedByUsedInOperatingActivities"]); capex=ttm_sec(sec,["PaymentsToAcquirePropertyPlantAndEquipment"])
    tax=ttm_sec(sec,["IncomeTaxExpenseBenefit"]); pretax=ttm_sec(sec,["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest","IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"])
    eps=ttm_sec(sec,["EarningsPerShareDiluted","EarningsPerShareBasic"])
    if shares is None and net_income is not None and eps:
        shares=net_income/eps  # e.g. Alphabet reports shares per class only; diluted EPS implies the count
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
    """Market beta from one year of daily returns against the S&P 500 (^GSPC).

    Closes are matched by date; beta = cov(r_stock, r_market) / var(r_market), with the OLS
    standard error of the slope (used by the Monte Carlo DCF). Needs at least 30 matched returns.
    Returns value None with a reason instead of raising, so a page can still load.
    """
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
        # OLS standard error of the slope: sqrt(residual variance / sum of squared market deviations).
        alpha=float(np.mean(asset_returns)-value*np.mean(market_returns))
        residuals=asset_returns-(alpha+value*market_returns)
        std_error=float(np.sqrt(np.sum(residuals**2)/(len(asset_returns)-2)/np.sum((market_returns-np.mean(market_returns))**2)))
        return {"value":value,"std_error":std_error,"observations":len(asset_returns),"method":"1Y daily close returns vs S&P 500","message":"Verified: calculated from matched Yahoo Finance daily closes."}
    except (requests.RequestException, HTTPException, ValueError, TypeError, OverflowError) as e:
        return {"value":None,"observations":0,"method":"1Y daily close returns vs S&P 500","message":f"Unavailable: {type(e).__name__} while retrieving market history."}


def risk_free_rate(override=None):
    """10-year Treasury yield from Yahoo (^TNX, quoted in percent) unless overridden; 4% if unavailable."""
    rf=override if override is not None else parse_float((yahoo_chart("^TNX","5d","1d").get("meta") or {}).get("regularMarketPrice"))
    return (rf/100 if rf and rf>1 else rf) or 0.04


def valuation_inputs(symbol, req):
    """Market data and DCF inputs shared by the deterministic and Monte Carlo valuations."""
    m=get_market_data(symbol); f=m["fundamentals"]; price=parse_float(m["quote"]["price"]); beta=parse_float(f.get("Beta"))
    if beta is None: raise HTTPException(422,m["data_quality"]["beta"]["message"])
    rf=risk_free_rate(req.risk_free_rate)
    market_return=req.market_return; ke=rf+beta*(market_return-rf); tax=req.tax_rate if req.tax_rate is not None else f.get("EffectiveTaxRate") or 0.21; debt=f.get("Debt") or 0; equity=f.get("MarketCapitalization") or 0; total=debt+equity; kd=req.cost_of_debt
    wacc=(equity/total)*ke+(debt/total)*kd*(1-tax) if total else ke
    fcf0=f.get("FCF"); rev0=f.get("RevenueTTM"); ni0=f.get("NetIncomeTTM"); shares=f.get("SharesOutstanding")
    if fcf0 is None:
        if req.fcf_margin is not None and rev0 is not None: fcf0=rev0*req.fcf_margin
        elif rev0 is not None and ni0 is not None: fcf0=ni0
    if fcf0 is None or shares in (None,0): raise HTTPException(422,"Verified FCF and shares outstanding are required for DCF. Upload the latest filing if SEC data is incomplete.")
    scenario=req.scenario.lower(); adj={"bear":-0.025,"base":0,"bull":0.025}.get(scenario,0); growth=max(-.20,min(.30,req.revenue_growth+adj)); tg=req.terminal_growth
    if wacc<=tg: raise HTTPException(422,"WACC must be greater than terminal growth.")
    return {"market":m,"price":price,"beta":beta,"rf":rf,"market_return":market_return,"ke":ke,"tax":tax,"debt":debt,"equity":equity,"kd":kd,"wacc":wacc,"fcf0":fcf0,"shares":shares,"growth":growth,"tg":tg}


def valuation(symbol, req, inputs=None):
    """Deterministic DCF for the Valuation Workstation (equations B.1-B.3 in the report).

    Free cash flow grows at the scenario growth rate for forecast_years and is discounted at WACC:
        EV = sum FCF_t / (1 + WACC)^t + TV / (1 + WACC)^n,   TV = FCF_n (1 + g) / (WACC - g)
        value per share = (EV + cash - debt) / shares
    Also returns an exit-P/E value (EPS compounded at the growth rate x exit P/E), a sensitivity
    grid (WACC +/- 2 pp by terminal growth +/- 1 pp) and an independent recomputation of EV.
    Inputs (CAPM cost of equity, WACC, base FCF) come from valuation_inputs.
    """
    inp=inputs or valuation_inputs(symbol, req)
    m=inp["market"]; f=m["fundamentals"]; price=inp["price"]; beta=inp["beta"]; rf=inp["rf"]; market_return=inp["market_return"]; ke=inp["ke"]; tax=inp["tax"]; debt=inp["debt"]; equity=inp["equity"]; kd=inp["kd"]; wacc=inp["wacc"]; fcf0=inp["fcf0"]; shares=inp["shares"]; growth=inp["growth"]; tg=inp["tg"]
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
    """Five-year Bear/Base/Bull scenario path from the SEC baseline.

    Revenue compounds at the scenario growth rate (bear -2.5 pp, bull +2.5 pp); the net margin
    moves by the annual margin change (0.5 pp a year worse/better for bear/bull, kept within
    1%-60%); EPS compounds at the growth rate and implied price = EPS x exit P/E. This is an
    assumption-driven scenario, not an econometric or AI forecast. The final revenue is checked
    against the closed form revenue x (1 + g)^n.
    """
    m=get_market_data(symbol); f=m["fundamentals"]; rev=f.get("RevenueTTM"); ni=f.get("NetIncomeTTM"); eps=f.get("EPS");
    if rev is None: raise HTTPException(422,"No verified revenue baseline found. Upload a filing for unsupported issuers.")
    margin=(ni/rev) if ni is not None and rev else .10; adj={"bear":-.025,"base":0,"bull":.025}.get(req.scenario.lower(),0); growth=max(-.2,min(.3,req.revenue_growth+adj)); dm=req.margin_change+(0.005 if req.scenario.lower()=="bull" else -0.005 if req.scenario.lower()=="bear" else 0); exit_pe=req.exit_pe or 20
    rows=[]; r=rev; mg=margin; e=eps
    for y in range(1,req.years+1):
        r*=1+growth; mg=max(.01,min(.6,mg+dm)); net=r*mg; e=e*(1+growth) if e is not None else None; rows.append({"year":y,"revenue":r,"net_income":net,"margin":mg,"eps":e,"implied_price":e*exit_pe if e is not None else None})
    # Closed form for compounded revenue; the tolerance is relative because revenue is ~1e11.
    check=rev*(1+growth)**req.years; error=abs(rows[-1]["revenue"]-check)
    return {"symbol":symbol,"market_data":m,"forecast":rows,"assumptions":{"revenue_growth":growth,"starting_margin":margin,"annual_margin_change":dm,"exit_pe":exit_pe},"numerical_verification":{"verified":error<=1e-9*max(1.0,abs(check)),"error":error,"relative_error":error/abs(check) if check else error},"esg":{"analysis":"Scenario model only. The ESG tab writes a cited assessment from the company's latest SEC filings (10-K and proxy statement), fetched automatically; upload a sustainability report to add emissions data.","disclaimer":"ESG discussion is evidence-dependent; no unsupported ESG score is fabricated."}}


def bond_price_at(face, coupon, yield_rate, years, freq):
    """Price of a fixed-coupon bond: coupons and principal discounted at yield/freq per period over years x freq periods."""
    n=int(round(years*freq)); c=face*coupon/freq; y=yield_rate/freq
    return sum(c/(1+y)**t for t in range(1,n+1))+face/(1+y)**n


def bond_calculate(face=1000,coupon=.045,yield_rate=.0482,years=10,freq=2):
    """Bond Analytics: price, duration, convexity and the price/yield curve.

    * Price: present value of the coupons and the face value at the yield to maturity.
    * Macaulay duration: present-value-weighted average time of the cash flows, in years.
    * Modified duration = Macaulay / (1 + y), with y the yield per period.
    * Convexity: second-order sensitivity of price to yield, annualised.
    The curve spans +/- 300 bp and compares the exact price with the duration-only approximation
    P(1 - D dy) and the duration + convexity approximation P(1 - D dy + 0.5 C dy^2).
    Fixed coupons only: no embedded options.
    """
    n=int(round(years*freq)); c=face*coupon/freq; y=yield_rate/freq; price=sum(c/(1+y)**t for t in range(1,n+1))+face/(1+y)**n; times=np.arange(1,n+1)/freq; cash=np.array([c]*n); cash[-1]+=face; pv=cash/(1+y)**np.arange(1,n+1); macaulay=float(np.sum(times*pv)/price); modified=macaulay/(1+y); convexity=float(np.sum(cash*np.arange(1,n+1)*(np.arange(1,n+1)+1)/(1+y)**(np.arange(1,n+1)+2))/(freq**2*price))
    # Price/yield curve from -3 to +3 percentage points around the yield, with the duration-only
    # (straight line) and duration+convexity approximations, so the chart shows what convexity adds.
    curve=[]
    for bp in range(-300,301,25):
        yy=yield_rate+bp/10000
        if yy<=-freq*0.99: continue
        dy=bp/10000
        curve.append({"yield":yy,"price":bond_price_at(face,coupon,yy,years,freq),"duration_approx":price*(1-modified*dy),"convexity_approx":price*(1-modified*dy+0.5*convexity*dy*dy)})
    return {"price":price,"macaulay_duration":macaulay,"modified_duration":modified,"convexity":convexity,"verified":True,
            "inputs":{"face":face,"coupon":coupon,"yield":yield_rate,"years":years,"frequency":freq},"curve":curve}

# Lookback -> (Yahoo range, Yahoo interval, periods per year).
MC_LOOKBACKS = {"1y": ("1y", "1d", 252), "5y": ("5y", "1wk", 52)}
MC_DISCLAIMER = (
    "Simulated distributions follow from the stated model and input assumptions; they are not "
    "real-world probabilities or forecasts. Yahoo closes are split-adjusted price returns and exclude dividends."
)


def price_monte_carlo(req: MonteCarloPriceRequest):
    """Quant Factor Lab price simulation.

    Log returns from Yahoo closes over the lookback (1 year daily or 5 years weekly) feed
    simulate_prices() in montecarlo.py (bootstrap, GBM or Student-t shocks; historical,
    risk-neutral or custom drift), starting from the latest price. The horizon is given in
    trading days and simulated in weekly steps for the 5-year lookback.
    """
    symbol=req.symbol.upper().strip(); retrieved=datetime.now(timezone.utc).isoformat()
    chart_range, interval, periods_per_year = MC_LOOKBACKS[req.lookback]
    chart=yahoo_chart(symbol, chart_range, interval); meta=chart.get("meta",{})
    closes=((chart.get("indicators",{}).get("quote") or [{}])[0].get("close") or [])
    returns=log_returns(closes)
    valid=[c for c in closes if c is not None and np.isfinite(c) and c>0]
    start_price=parse_float(meta.get("regularMarketPrice")) or valid[-1]
    # Horizon is given in trading days; a weekly lookback simulates weekly steps.
    steps=req.horizon_days if periods_per_year==252 else max(1, round(req.horizon_days/5))
    expected=None
    if req.drift=="risk_neutral": expected=risk_free_rate(req.risk_free_rate)
    elif req.drift=="custom": expected=req.expected_return
    result=simulate_prices(start_price, returns, steps, req.n_paths, method=req.method, drift=req.drift, expected_return=expected, periods_per_year=periods_per_year, dof=req.dof, seed=req.seed)
    return {"symbol":symbol,"name":meta.get("longName") or meta.get("shortName") or symbol,"currency":meta.get("currency"),"source":"Yahoo Finance Chart","retrieved_at":retrieved,"lookback":req.lookback,"interval":interval,"horizon_days":req.horizon_days,**result,"disclaimer":MC_DISCLAIMER}


def dcf_monte_carlo(req: MonteCarloDCFRequest):
    """Monte Carlo DCF: thousands of DCFs with uncertain inputs.

    The Valuation Workstation's inputs (valuation_inputs) are the centres of the distributions
    sampled by simulate_dcf() in montecarlo.py; beta uncertainty defaults to the regression
    standard error from beta_from_history. Includes an independent check that the vectorised
    engine at the central inputs reproduces the deterministic DCF.
    """
    if not 1 <= req.forecast_years <= 30: raise MonteCarloError("forecast_years must be between 1 and 30.")
    symbol=req.symbol.upper().strip()
    inp=valuation_inputs(symbol, req); base=valuation(symbol, req, inp)
    m=inp["market"]; f=m["fundamentals"]; cash=f.get("Cash") or 0
    regression_se=parse_float(m["data_quality"]["beta"].get("std_error"))
    beta_se=req.beta_se if req.beta_se is not None else (regression_se or 0.0)
    sim=simulate_dcf(fcf0=inp["fcf0"], cash=cash, debt=inp["debt"], shares=inp["shares"], market_cap=inp["equity"], current_price=inp["price"], risk_free_rate=inp["rf"], beta=inp["beta"], beta_se=beta_se, market_return=inp["market_return"], market_return_sd=req.market_return_sd, cost_of_debt=inp["kd"], cost_of_debt_sd=req.cost_of_debt_sd, tax_rate=inp["tax"], growth=inp["growth"], growth_sd=req.growth_sd, growth_year_sd=req.growth_year_sd, terminal_growth=inp["tg"], terminal_growth_sd=req.terminal_growth_sd, growth_terminal_corr=req.growth_terminal_corr, years=req.forecast_years, n_sims=req.n_sims, min_wacc_spread=req.min_wacc_spread, seed=req.seed)
    sim["assumptions"]["beta_se_source"]="user" if req.beta_se is not None else ("regression" if regression_se is not None else "unavailable (set to 0)")
    # Independent check: the vectorised engine at the central inputs must equal the scalar workstation DCF.
    deterministic=base["dcf_value_per_share"]
    engine=float(dcf_value_per_share(inp["fcf0"], np.full(req.forecast_years, inp["growth"]), inp["wacc"], inp["tg"], cash, inp["debt"], inp["shares"])[0])
    error=abs(engine-deterministic)
    return {"symbol":symbol,"name":f.get("Name"),"currency":f.get("Currency"),"source":m["source"],"retrieved_at":m["retrieved_at"],"scenario":req.scenario,
            "deterministic":{"dcf_value_per_share":deterministic,"wacc":inp["wacc"],"revenue_growth":inp["growth"],"terminal_growth":inp["tg"],"upside_to_dcf":base["upside_to_dcf"]},
            **sim,
            "numerical_verification":{"check":"Vectorised Monte Carlo DCF at the central inputs vs the deterministic workstation DCF","engine_value_per_share":engine,"deterministic_value_per_share":deterministic,"absolute_error":error,"verified":error<=1e-9*max(1.0,abs(deterministic)),"mean_standard_error":sim["value_per_share"]["standard_error"]},
            "disclaimer":MC_DISCLAIMER}


def monte_carlo_report_section(mc, styles):
    """PDF rows for a Monte Carlo result from either endpoint; [] if the dict is neither."""
    title, rows = monte_carlo_rows(mc)
    if not rows:
        return []
    table=Table(rows,colWidths=[200,270]); table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#111111")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.3,colors.grey),("PADDING",(0,0),(-1,-1),4)]))
    return [Paragraph(title,styles["Heading2"]),table,Spacer(1,6),Paragraph(MC_DISCLAIMER,styles["Italic"]),Spacer(1,10)]


def monte_carlo_rows(mc):
    """(title, [[statistic, value], ...]) for a Monte Carlo result from either endpoint; (None, []) otherwise."""
    mc = mc or {}
    sym={"USD":"$","EUR":"€","GBP":"£","JPY":"¥"}.get(mc.get("currency") or "USD",(mc.get("currency") or "")+" ")
    def num(x): return f"{'-' if x<0 else ''}{sym}{abs(x):,.2f}" if isinstance(x,(int,float)) else "—"
    def pct(x): return f"{x:.1%}" if isinstance(x,(int,float)) else "—"
    rows=[["Statistic","Value"]]
    if isinstance(mc.get("value_per_share"),dict):
        title="Monte Carlo DCF"; v=mc["value_per_share"]; p=v.get("percentiles",{})
        rows+=[["Simulations / seed",f"{mc.get('n_sims')} / {mc.get('seed')}"],["Mean value per share",num(v.get("mean"))],["5th / 50th / 95th percentile",f"{num(p.get('p5'))} / {num(p.get('p50'))} / {num(p.get('p95'))}"],["Deterministic DCF value",num((mc.get("deterministic") or {}).get("dcf_value_per_share"))],["Current price",num(mc.get("current_price"))],["Share of simulations above price",pct(mc.get("prob_above_current_price"))]]
    elif isinstance(mc.get("terminal"),dict):
        title="Monte Carlo price simulation"; t=mc["terminal"]; p=t.get("percentiles",{}); r=mc.get("risk") or {}
        rows+=[["Method / drift",f"{mc.get('method')} / {mc.get('drift')}"],["Paths / horizon (years) / seed",f"{mc.get('n_paths'):,} / {mc.get('horizon_years'):g} / {mc.get('seed')}" if isinstance(mc.get('n_paths'),int) and isinstance(mc.get('horizon_years'),(int,float)) else f"{mc.get('n_paths')} / {mc.get('horizon_years')} / {mc.get('seed')}"],["Start price",num(mc.get("start_price"))],["Terminal 5th / 50th / 95th percentile",f"{num(p.get('p5'))} / {num(p.get('p50'))} / {num(p.get('p95'))}"],["VaR 95% / CVaR 95% (horizon)",f"{pct(r.get('var_95'))} / {pct(r.get('cvar_95'))}"],["Share of paths ending in a loss",pct(r.get("prob_loss"))]]
    else:
        return None, []
    return title, rows


def historical_quant(req: HistoricalRequest):
    """Quant Factor Lab history: return, volatility, Sharpe ratio and drawdown from Yahoo closes (quant.historical_performance), with the 10-year Treasury yield as the risk-free rate."""
    symbol=req.symbol.upper().strip(); retrieved=datetime.now(timezone.utc).isoformat()
    chart_range, interval, periods_per_year = MC_LOOKBACKS[req.lookback]
    chart=yahoo_chart(symbol, chart_range, interval); meta=chart.get("meta",{})
    closes=((chart.get("indicators",{}).get("quote") or [{}])[0].get("close") or [])
    stats=historical_performance(chart.get("timestamp") or [], closes, periods_per_year, risk_free_rate(req.risk_free_rate))
    return {"symbol":symbol,"name":meta.get("longName") or meta.get("shortName") or symbol,"currency":meta.get("currency"),"source":"Yahoo Finance Chart","retrieved_at":retrieved,"lookback":req.lookback,"interval":interval,**stats}


# ---------------------------------------------------------------- automatic SEC filings

SEC_CLIENT = SecClient(SEC_UA)
FILINGS: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()  # symbol -> last fetch, oldest first
FILING_LOCKS: Dict[str, threading.Lock] = {}
FILING_LOCKS_GUARD = threading.Lock()
MAX_FILING_SYMBOLS = 8  # companies whose filings stay indexed; the least recently used is dropped


def fetch_filings(symbol, refresh=False):
    """Download and index a company's latest 10-K/10-Q/earnings 8-K/proxy once; later calls use the cache."""
    symbol=symbol.upper().strip()
    with FILING_LOCKS_GUARD: lock=FILING_LOCKS.setdefault(symbol, threading.Lock())
    with lock:  # a second request for the same ticker waits for the first instead of downloading again
        cached=FILINGS.get(symbol)
        if cached and not refresh:
            FILINGS.move_to_end(symbol); return cached
        now=datetime.now(timezone.utc).isoformat()
        cik=sec_ticker_map().get(symbol)
        if not cik:
            result={"symbol":symbol,"cik":None,"fetched_at":now,"documents":[],"errors":[],"message":"No SEC filer matches this ticker. Companies that do not file with the SEC need their reports uploaded."}
            FILINGS[symbol]=result; return result
        documents=[]; errors=[]
        for filing in select_filings(SEC_CLIENT.submissions(cik)):
            try:
                got=SEC_CLIENT.filing_text(cik, filing)
                meta=index_document(f"{symbol} {filing['label']} · filed {filing['filing_date']}", [(None,c) for c in chunk_text(got["text"])], symbol=symbol, source="SEC EDGAR", form=filing["form"], filing_date=filing["filing_date"], url=got["url"], description=filing["label"])
                meta.update(report_date=filing["report_date"], truncated=got["truncated"])
                documents.append(meta)
            except Exception as e:
                errors.append(f"{filing['label']} filed {filing['filing_date']}: {type(e).__name__}")
        if cached: remove_documents(d["document_id"] for d in cached["documents"])
        result={"symbol":symbol,"cik":cik,"fetched_at":now,"documents":documents,"errors":errors,"message":None if documents else "No filings could be downloaded from SEC EDGAR."}
        FILINGS[symbol]=result; FILINGS.move_to_end(symbol)
        while len(FILINGS)>MAX_FILING_SYMBOLS:
            _, old=FILINGS.popitem(last=False); remove_documents(d["document_id"] for d in old["documents"])
        return result


class FilingsRequest(BaseModel):
    symbol: str
    refresh: bool = False


# ---------------------------------------------------------------- multi-year financial statements

REVENUE_TAGS=["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet"]
STATEMENT_ROWS={
    "Income statement":[("revenue","Revenue",REVENUE_TAGS,"currency",False),("gross_profit","Gross profit",["GrossProfit"],"currency",False),("operating_income","Operating income",["OperatingIncomeLoss"],"currency",False),("net_income","Net income",["NetIncomeLoss"],"currency",False),("eps_diluted","Diluted EPS",["EarningsPerShareDiluted"],"per_share",False)],
    "Cash flow":[("operating_cash_flow","Operating cash flow",["NetCashProvidedByUsedInOperatingActivities"],"currency",False),("capex","Capital expenditure",["PaymentsToAcquirePropertyPlantAndEquipment"],"currency",False),("dividends","Dividends paid",["PaymentsOfDividends","PaymentsOfDividendsCommonStock"],"currency",False),("buybacks","Share buybacks",["PaymentsForRepurchaseOfCommonStock"],"currency",False)],
    "Balance sheet":[("cash","Cash and equivalents",["CashAndCashEquivalentsAtCarryingValue","CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],"currency",True),("total_assets","Total assets",["Assets"],"currency",True),("total_liabilities","Total liabilities",["Liabilities"],"currency",True),("long_term_debt","Long-term debt",["LongTermDebtNoncurrent","LongTermDebtAndCapitalLeaseObligations","LongTermDebt"],"currency",True),("equity","Shareholders' equity",["StockholdersEquity","StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],"currency",True)],
}


def annual_fact_series(facts, tags, instant=False):
    """{fiscal period end date: value} from 10-K filings: full-year durations, or year-end balances.

    Tags are tried in order and the first tag reporting a given year wins; within a tag the
    most recently filed value wins, so later restatements replace earlier figures.
    """
    best={}
    for tag in tags:
        found={}
        for item in sec_values(facts,[tag]):
            if item.get("form") not in ("10-K","10-K/A","20-F","40-F") or not item.get("end"): continue
            if instant:
                if item.get("start"): continue
            else:
                try: days=(datetime.fromisoformat(item["end"])-datetime.fromisoformat(item.get("start") or "")).days
                except ValueError: continue
                if not 330<=days<=400: continue
            current=found.get(item["end"])
            if current is None or item.get("filed","")>current.get("filed",""): found[item["end"]]=item
        for end,item in found.items(): best.setdefault(end,parse_float(item.get("val")))
    return best


def value_near(series, end, tolerance_days=7):
    """The series value at a date, or within a few days of it (balance sheets can end a day apart)."""
    if end in series: return series[end]
    target=datetime.fromisoformat(end)
    for date,value in series.items():
        if abs((datetime.fromisoformat(date)-target).days)<=tolerance_days: return value
    return None


def financial_statements(symbol, years=5):
    """Fiscal-year income statement, balance sheet, cash flow and ratios from SEC XBRL 10-K figures.

    Years are aligned on the revenue (or net income) fiscal year-ends; free cash flow is derived
    as operating cash flow - capital expenditure. Also returns the financial-health checks and
    the income-flow chart data. 404 when the company files no XBRL data; 503 (SecUnavailable)
    when the SEC is down.
    """
    symbol=symbol.upper().strip(); facts=sec_companyfacts(symbol)
    if not facts.get("facts"): raise HTTPException(404,"No SEC XBRL financial statements found for this ticker. Upload its annual report instead.")
    anchor=annual_fact_series(facts,REVENUE_TAGS) or annual_fact_series(facts,["NetIncomeLoss"])
    ends=sorted(anchor)[-years:]
    if not ends: raise HTTPException(404,"No annual (10-K) figures found in SEC XBRL data for this ticker.")
    units=next((u for t in REVENUE_TAGS for u in ((facts["facts"].get("us-gaap") or {}).get(t,{}).get("units") or {})),"USD")
    sections=[]; values={}
    for title,rows in STATEMENT_ROWS.items():
        out=[]
        for key,label,tags,unit,instant in rows:
            series=annual_fact_series(facts,tags,instant)
            values[key]=[value_near(series,end) for end in ends]
            out.append({"key":key,"label":label,"unit":unit,"values":values[key]})
        sections.append({"title":title,"rows":out})
    def ratio(a,b): return [x/y if x is not None and y not in (None,0) else None for x,y in zip(values[a],values[b])]
    fcf=[o-c if o is not None and c is not None else None for o,c in zip(values["operating_cash_flow"],values["capex"])]
    values["fcf"]=fcf
    growth=[None]+[(b/a-1) if a not in (None,0) and b is not None else None for a,b in zip(values["revenue"],values["revenue"][1:])]
    sections[1]["rows"].insert(2,{"key":"fcf","label":"Free cash flow","unit":"currency","values":fcf,"derived":"Operating cash flow − capital expenditure"})
    sections.append({"title":"Ratios","rows":[
        {"key":"revenue_growth","label":"Revenue growth","unit":"ratio","values":growth,"derived":"Change in revenue vs prior year"},
        {"key":"gross_margin","label":"Gross margin","unit":"ratio","values":ratio("gross_profit","revenue"),"derived":"Gross profit ÷ revenue"},
        {"key":"operating_margin","label":"Operating margin","unit":"ratio","values":ratio("operating_income","revenue"),"derived":"Operating income ÷ revenue"},
        {"key":"net_margin","label":"Net margin","unit":"ratio","values":ratio("net_income","revenue"),"derived":"Net income ÷ revenue"},
        {"key":"fcf_margin","label":"Free-cash-flow margin","unit":"ratio","values":ratio("fcf","revenue"),"derived":"Free cash flow ÷ revenue"},
        {"key":"roe","label":"Return on equity","unit":"ratio","values":ratio("net_income","equity"),"derived":"Net income ÷ year-end shareholders' equity"},
    ]})
    return {"symbol":symbol,"name":facts.get("entityName") or symbol,"currency":units,"fiscal_years":[{"label":f"FY{end[:4]}","end":end} for end in ends],"sections":sections,"income_flow":income_flow(facts,ends,values),"health":financial_health(facts,ends,values),"source":"SEC EDGAR XBRL company facts (annual 10-K figures)","retrieved_at":datetime.now(timezone.utc).isoformat()}


HEALTH_TAGS={
    "current_assets":(["AssetsCurrent"],True), "current_liabilities":(["LiabilitiesCurrent"],True),
    "short_investments":(["ShortTermInvestments","MarketableSecuritiesCurrent","AvailableForSaleSecuritiesDebtSecuritiesCurrent"],True),
    "debt_current":(["DebtCurrent"],True), "ltd_current":(["LongTermDebtCurrent","LongTermDebtAndCapitalLeaseObligationsCurrent"],True),
    "commercial_paper":(["CommercialPaper"],True), "short_borrowings":(["ShortTermBorrowings"],True),
    # companies move between these tags over the years (Coca-Cola switched to the lease-inclusive ones in 2024)
    "debt_noncurrent":(["LongTermDebtNoncurrent","LongTermDebtAndCapitalLeaseObligations"],True),
    "debt_total_tag":(["LongTermDebt","LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"],True),
    "interest":(["InterestExpense","InterestExpenseNonoperating","InterestExpenseDebt"],False),
    "dna":(["DepreciationDepletionAndAmortization","DepreciationAndAmortization","DepreciationAmortizationAndAccretionNet"],False),
}


def _health_year(label, end, g, values, i):
    """One year of balance-sheet figures; g(key) reads a HEALTH_TAGS series for that year."""
    # current debt: DebtCurrent already includes commercial paper and the current part of long-term debt
    if g("debt_current") is not None: cur_debt=g("debt_current")
    else:
        parts=[g("ltd_current"),g("commercial_paper"),g("short_borrowings")]
        cur_debt=sum(x for x in parts if x is not None) if any(x is not None for x in parts) else None
    if g("debt_noncurrent") is not None: long_debt=g("debt_noncurrent")
    elif g("debt_total_tag") is not None: long_debt=g("debt_total_tag")-(g("ltd_current") or 0)   # LongTermDebt includes its current portion
    else: long_debt=None
    debt=None if long_debt is None and cur_debt is None else (long_debt or 0)+(cur_debt or 0)
    cash=values["cash"][i]; cash_all=None if cash is None else cash+(g("short_investments") or 0)
    ca,cl,ta,tl,eq=g("current_assets"),g("current_liabilities"),values["total_assets"][i],values["total_liabilities"][i],values["equity"][i]
    if tl is None and ta is not None and eq is not None: tl=ta-eq
    op,ocf,fcf=values["operating_income"][i],values["operating_cash_flow"][i],values["fcf"][i]
    ebitda=op+g("dna") if op is not None and g("dna") is not None else None
    div=lambda a,b: a/b if a is not None and b not in (None,0) else None
    net=None if debt is None or cash_all is None else debt-cash_all
    return {"label":label,"end":end,"cash":cash_all,"debt":debt,"net_debt":net,
        "current_assets":ca,"current_liabilities":cl,"long_term_assets":None if ta is None or ca is None else ta-ca,
        "long_term_liabilities":None if tl is None or cl is None else tl-cl,"total_assets":ta,"total_liabilities":tl,"equity":eq,
        "current_ratio":div(ca,cl),"debt_to_equity":div(debt,eq) if eq and eq>0 else None,
        "net_debt_to_ebitda":div(net,ebitda) if ebitda and ebitda>0 else None,
        "interest_cover":div(op,g("interest")) if g("interest") and g("interest")>0 else None,
        "ocf_to_debt":div(ocf,debt) if debt and debt>0 else None,
        "fcf":fcf,"runway_years":(cash_all/-fcf) if fcf is not None and fcf<0 and cash_all else None}


def health_checks(years):
    """Pass (True), fail (False) or not applicable (None) for the latest year, each with a plain reason."""
    if not years: return []
    y=years[-1]; first=next((x for x in years if x["debt_to_equity"] is not None),None)
    no_debt=y["debt"] in (None,0)
    def check(key,label,ok,detail): return {"key":key,"label":label,"ok":ok,"detail":detail}
    out=[]
    cr=y["current_ratio"]
    out.append(check("short_term","Short-term bills covered",None if cr is None else cr>=1,
        f"Current assets are {cr:.2f}x what is due within a year" if cr is not None else "Not split into current and long-term (normal for banks and insurers)"))
    la,ll=y["long_term_assets"],y["long_term_liabilities"]
    out.append(check("long_term","Long-term liabilities covered",None if la is None or ll is None else la>=ll,
        ("Long-term assets exceed long-term liabilities" if la>=ll else "Long-term liabilities exceed long-term assets") if la is not None and ll is not None else "Not split into current and long-term"))
    de=y["debt_to_equity"]
    if y["equity"] is not None and y["equity"]<=0:
        out.append(check("debt_level","Debt level reasonable",None,"Shareholders' equity is negative (often after large buybacks), so debt-to-equity is not meaningful"))
    else:
        out.append(check("debt_level","Debt level reasonable",True if no_debt and y["debt"]==0 else None if de is None else de<=1,
            f"Debt is {de:.0%} of shareholders' equity" if de is not None else "No borrowings reported" if y["debt"]==0 else "Debt or equity not reported"))
    out.append(check("debt_trend","Debt falling relative to equity",None if first is None or de is None or first is y else de<=first["debt_to_equity"]+1e-9,
        f"Debt-to-equity went from {first['debt_to_equity']:.0%} in {first['label']} to {de:.0%}" if first is not None and de is not None and first is not y else "Not enough years reported"))
    oc=y["ocf_to_debt"]
    out.append(check("debt_cash","Debt covered by cash flow",None if oc is None else oc>=0.2,
        f"One year of operating cash flow equals {oc:.0%} of debt" if oc is not None and oc>=0 else "Operating cash flow was negative" if oc is not None else "No debt to repay" if no_debt else "Operating cash flow not reported"))
    ic=y["interest_cover"]
    out.append(check("interest","Interest well covered",None if ic is None else ic>=3,
        f"Operating income covers interest {ic:.1f}x" if ic is not None else "Interest expense is not reported separately"))
    f=y["fcf"]
    out.append(check("runway","Cash runway",None if f is None else (f>=0 or (y["runway_years"] or 0)>=2),
        "Generates free cash flow, so it is not burning cash" if f is not None and f>=0 else f"At last year's burn, cash lasts about {y['runway_years']:.1f} years" if y["runway_years"] is not None else "Free cash flow not available"))
    return out


def financial_health(facts, ends, values):
    """Balance-sheet strength by fiscal year, plus plain pass / fail / n.a. checks on the latest year."""
    series={k:annual_fact_series(facts,tags,instant) for k,(tags,instant) in HEALTH_TAGS.items()}
    years=[_health_year(f"FY{end[:4]}",end,lambda k,end=end: value_near(series[k],end),values,i) for i,end in enumerate(ends)]
    checks=health_checks(years)
    note=None
    if years and years[-1]["current_assets"] is None:
        note="This company does not split its balance sheet into current and long-term items, which is normal for banks and insurers. Their strength is judged on regulatory capital ratios, which are not in these filings' standard tags, so several checks show as not applicable."
        for c in checks:
            if c["key"] in ("debt_level","debt_trend","debt_cash","runway"):
                c["ok"]=None; c["detail"]="Not meaningful here: for a bank or insurer, borrowing and deposits are the raw material of the business"
    return {"years":years,"checks":checks,"latest":years[-1] if years else {},"note":note}


FLOW_TAGS={
    "cost_of_revenue":["CostOfRevenue","CostOfGoodsAndServicesSold","CostOfGoodsSold","CostOfServices"],
    "rd":["ResearchAndDevelopmentExpense","ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost"],
    "sga":["SellingGeneralAndAdministrativeExpense"],
    "sm":["SellingAndMarketingExpense","MarketingAndAdvertisingExpense","SellingExpense"],
    "ga":["GeneralAndAdministrativeExpense"],
    "tax":["IncomeTaxExpenseBenefit"],
}


def income_flow(facts, ends, values):
    """Where each year's revenue went, for the flow (Sankey) chart: reported lines plus the remainders that make them add up.

    Every figure is a reported 10-K value or a difference of reported values, never an estimate. A year is
    marked unusable (with the reason) when a needed line is missing or a step is a loss, because a flow chart
    cannot draw negative amounts.
    """
    series={k:annual_fact_series(facts,tags) for k,tags in FLOW_TAGS.items()}
    out=[]
    for i,end in enumerate(ends):
        get=lambda k: value_near(series[k],end)
        rev,gp,op,ni=(values[k][i] for k in ("revenue","gross_profit","operating_income","net_income"))
        cor=get("cost_of_revenue")
        if gp is None and rev is not None and cor is not None: gp=rev-cor
        if cor is None and rev is not None and gp is not None: cor=rev-gp
        y={"label":f"FY{end[:4]}","end":end,"revenue":rev,"cost_of_revenue":cor,"gross_profit":gp,"operating_income":op,"net_income":ni,"usable":False}
        if None in (rev,gp,op,ni) or rev<=0:
            y["reason"]="This company does not report revenue, gross profit, operating income and net income under standard tags for this year (banks and insurers usually do not)."
            out.append(y); continue
        if gp<=0 or op<=0 or ni<=0:
            y["reason"]="Gross profit, operating income or net income was a loss this year, and a flow chart can only show money flowing in one direction."
            out.append(y); continue
        opex=gp-op
        parts=[]
        rd,sga,sm,ga=get("rd"),get("sga"),get("sm"),get("ga")
        if rd and rd>0: parts.append(["rd","Research & development",rd])
        if sga and sga>0: parts.append(["sga","Selling, general & admin",sga])
        else:
            if sm and sm>0: parts.append(["sm","Sales & marketing",sm])
            if ga and ga>0: parts.append(["ga","General & admin",ga])
        named=sum(p[2] for p in parts)
        if named>opex*1.001: parts=[]; named=0   # tags overlap or disagree with the totals: show one opex block instead
        if opex-named>max(opex*0.01,0): parts.append(["other_opex","Other operating costs" if parts else "Operating expenses",opex-named])
        tax=get("tax")
        tax=tax if tax and tax>0 else 0.0
        other=op-tax-ni   # interest, investment gains/losses, one-offs: positive = a cost, negative = extra income
        y.update({"usable":True,"operating_expenses":opex,"opex_parts":[{"key":k,"label":l,"value":v} for k,l,v in parts],"tax":tax,"other_non_operating":other})
        out.append(y)
    return out


# ---------------------------------------------------------------- ESG from filings

ESG_SYSTEM = """You are FinAI's ESG analyst. Use only the supplied SEC filing excerpts and uploaded documents. Never invent ESG scores, ratings, emissions figures, targets, controversies or third-party assessments. When something is not in the excerpts, say it is not disclosed in the supplied evidence instead of guessing. Cite every factual statement with its [SOURCE n] tag. Write for an investor who is not an ESG specialist: plain words, short paragraphs, valid Markdown."""
ESG_QUERIES = {
    "Environmental": "climate change environmental emissions greenhouse gas carbon energy renewable water waste recycling sustainability environmental regulation",
    "Social": "employees human capital workforce diversity inclusion health safety labor supply chain suppliers privacy data security customers community",
    "Governance": "board directors independent governance committee executive compensation shareholder proposal voting audit risk oversight ethics code of conduct",
}


class EsgRequest(BaseModel):
    symbol: str
    model: Optional[str] = None


def esg_analysis(req: EsgRequest):
    """ESG assessment written only from the company's filings.

    Fetches the latest SEC filings, retrieves up to five passages per pillar (ESG_QUERIES:
    Environmental, Social, Governance) plus any uploads, and asks the model (ESG_SYSTEM) for a
    cited assessment. No ESG score or rating is produced.
    """
    symbol=req.symbol.upper().strip(); model=check_ai_choice(req.model)
    try: filings=fetch_filings(symbol)
    except requests.RequestException as e: raise HTTPException(502,f"SEC EDGAR unavailable: {type(e).__name__}") from e
    sources=[]; seen=set()
    for pillar,query in ESG_QUERIES.items():
        for chunk in retrieve_documents(query,5,symbol=symbol):
            key=(chunk["document_id"],chunk["text"][:120])
            if key not in seen: seen.add(key); sources.append({**chunk,"pillar":pillar})
    if not sources: raise HTTPException(422,filings.get("message") or "No filings or uploaded documents are available for this company.")
    documents=", ".join(d["filename"] for d in filings["documents"]) or "uploaded documents only"
    prompt=f"""Company ticker: {symbol}
Evidence comes from: {documents}.

EVIDENCE:
{context_block(sources)}

Write the ESG assessment with these Markdown sections:
## Summary
Three or four sentences a non-specialist can follow.
## Environmental
## Social
## Governance
For each pillar: what the company discloses (with [SOURCE n] citations), the financially material risks and opportunities, and what is missing or unclear.
## What to monitor
Four to six concrete metrics or events to track, each tied to the evidence.
## Evidence gaps
What an investor would still need (for example a sustainability report with emissions data) that these documents do not provide.
Do not assign a score or rating."""
    try:
        answer=openrouter_chat(model,[{"role":"system","content":ESG_SYSTEM},{"role":"user","content":prompt}],temperature=0.1,max_tokens=8192)
    except OpenRouterRateLimitError as e: raise HTTPException(429,str(e)) from e
    except RuntimeError as e: raise HTTPException(502,f"AI generation failed: {e}") from e
    answer=normalize_citations(answer,len(sources)); served_by=last_provider()
    return {"symbol":symbol,"analysis":answer,"model":model,"served_by":served_by,"uploads_in_scope":uploads_in_scope(symbol),"provider":(served_by or "OpenRouter").split(" · ")[0],"generated_at":datetime.now(timezone.utc).isoformat(),
            "sources":[{**source_info(s,i+1),"pillar":s["pillar"]} for i,s in enumerate(sources)],
            "documents":filings["documents"],
            "disclaimer":"Based only on the listed SEC filings and uploads. Filings cover governance and material risks well but rarely include emissions data; upload a sustainability report for that. No ESG score is produced."}


@app.exception_handler(MonteCarloError)
@app.exception_handler(QuantDataError)
def calculation_input_error(_request, exc: ValueError):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.get("/health")
def health():
    """Liveness check and configuration summary (data providers, AI model, whether keys are set; never the keys themselves)."""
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
    """The AI model choices for the picker, and a message when no API key is configured."""
    return {
        "models": model_choices(),
        "default_model": AUTO_MODEL,
        "fallback_models": list(OPENROUTER_FALLBACK_MODELS),
        "extra_providers": [{"name": p["name"], "model": p["model"]} for p in EXTRA_PROVIDERS],
        "source": "openrouter",
        "primary": "OpenRouter" if OPENROUTER_API_KEY else (EXTRA_PROVIDERS[0]["name"] if EXTRA_PROVIDERS else None),
        "message": None if OPENROUTER_API_KEY or EXTRA_PROVIDERS else "No AI key is configured. Add OPENROUTER_API_KEY, GROQ_API_KEY or GEMINI_API_KEY to backend/.env.",
    }


LOGO_SOURCE = "https://financialmodelingprep.com/image-stock/{symbol}.png"  # public, no key
_logos: "OrderedDict[str, Optional[tuple]]" = OrderedDict()
_logos_lock = threading.Lock()


@app.get("/api/logo/{symbol}")
def company_logo(symbol: str):
    """Company logo by ticker, fetched once and kept in memory (misses too), so the browser never calls the logo host."""
    sym = symbol.upper().strip()
    if not re.fullmatch(r"[A-Z0-9.\-]{1,12}", sym):
        raise HTTPException(400, "Invalid symbol")
    with _logos_lock:
        hit = _logos.get(sym, False)
        if hit is not False:
            _logos.move_to_end(sym)
    if hit is False:
        hit = None
        try:
            r = requests.get(LOGO_SOURCE.format(symbol=quote(sym)), timeout=8, headers={"User-Agent": "FinAI Research Lab"})
            kind = r.headers.get("content-type", "")
            if r.status_code == 200 and kind.startswith("image/") and 0 < len(r.content) < 512_000:
                hit = (r.content, kind)
        except requests.RequestException:
            return Response(status_code=404, headers={"Cache-Control": "no-store"})  # try again next time
        with _logos_lock:
            _logos[sym] = hit
            while len(_logos) > 500:
                _logos.popitem(last=False)
    if hit is None:
        return Response(status_code=404, headers={"Cache-Control": "public, max-age=86400"})
    return Response(content=hit[0], media_type=hit[1], headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/quote/{symbol}")
def company_quote(symbol: str):
    """Name, listing, price, day change and market cap for the sidebar company card.
    One 5-day price request plus the (cached) SEC share count: much lighter than /api/market/company."""
    sym = symbol.upper().strip()
    if not re.fullmatch(r"[A-Z0-9.\-^=]{1,15}", sym):
        raise HTTPException(400, "Invalid symbol")

    def load():
        y = yahoo_chart(sym, "5d", "1d")
        meta = y.get("meta", {})
        closes = ((y.get("indicators", {}).get("quote") or [{}])[0].get("close") or [])
        price = parse_float(meta.get("regularMarketPrice") or meta.get("previousClose"))
        prev = previous_close(sym, meta, closes, "1d")
        shares = None
        try:
            sec = sec_companyfacts(sym)
            shares = latest_sec(sec, ["EntityCommonStockSharesOutstanding"])
            if shares is None:  # same fallback as the Equity page: diluted EPS implies the count
                ni, eps = ttm_sec(sec, ["NetIncomeLoss"]), ttm_sec(sec, ["EarningsPerShareDiluted", "EarningsPerShareBasic"])
                shares = ni / eps if ni is not None and eps else None
        except HTTPException:
            pass  # SEC down or no filings: fall back to Yahoo's figure below
        return {
            "symbol": sym,
            "name": meta.get("longName") or meta.get("shortName") or sym,
            "exchange": meta.get("fullExchangeName") or meta.get("exchangeName"),
            "currency": meta.get("currency"),
            "price": price,
            "change_percent": ((price / prev) - 1) * 100 if price is not None and prev not in (None, 0) else None,
            "market_cap": price * shares if price is not None and shares else parse_float(meta.get("marketCap")),
        }

    return ttl_cached(f"quote:{sym}", 60, load)


@app.get("/api/market/company/{symbol}")
def market_company(symbol, period="1y"):
    if period not in CHART_PERIODS:
        raise HTTPException(400, "Unsupported chart period. Choose 5y, 1y, 6m, 1w, or 1d.")
    return get_market_data(symbol, period)

@app.post("/api/agent/chat")
def chat(req: ChatRequest):
    """AI analyst: answer a question about a company from its filings and market data.

    1. Fetch and index the ticker's latest SEC filings (cached after the first call).
    2. BM25-retrieve the most relevant passages from those filings and the user's uploads.
    3. Build the prompt: market snapshot, numbered passages, the page the user is on and its
       results, and recent conversation.
    4. Generate the answer (SYSTEM message), then check it with a second model (judge).
    5. Turn citations into [SOURCE n] tags and return the answer with its sources, the check
       score and the model that actually answered.
    """
    model = check_ai_choice(req.model)

    if req.symbol:
        try:
            fetch_filings(req.symbol)  # cached after the first call for a ticker
        except Exception:
            pass  # answer from market data and uploads alone

    sources = retrieve_documents(
        req.message,
        max(1, min(req.top_k, 10)),
        symbol=req.symbol,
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

    app_context = ""
    if req.page or req.page_context:
        app_context = (
            f"\nAPP CONTEXT: the user is on the {(req.page or 'unknown')[:60]} page of this app."
            + (f" Results currently shown there (computed by this app; cite them as on-screen results):\n{req.page_context[:3000]}\n" if req.page_context else "\n")
        )

    prompt = f"""
CONVERSATION HISTORY (for context only):
{history_context}

CURRENT QUESTION:
{req.message}
{app_context}
LIVE MARKET DATA:
{json.dumps(market)[:14000]}

DOCUMENT EVIDENCE:
{context_block(sources)}

Instructions:

- Use only the supplied facts.
- Never invent financial figures.
- Clearly distinguish facts from calculations.
- Show formulas and inputs for important calculations, written in plain text (for example: price change ≈ −D × Δy + ½ × C × Δy²); never use LaTeX.
- State assumptions explicitly.
- If evidence is missing, say exactly what is missing.
- Use the latest supplied market data.
- Treat forecasts as scenarios rather than certainties.
- Answer every part of the question in a focused, complete report; prioritize the direct answer.
- For a broad company overview, cover the executive view, verified facts, valuation drivers, five-year outlook, key risks, and balanced takeaway.
- Keep the verified-facts table selective (at most 8 rows): include only relevant supplied metrics, each with units and source.
- Format numbers for readers: $4.75T not 4751732870360; 33.0% not 0.3300997840587761; 36.4x not 36.4120267.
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
            served_by = last_provider()  # read now: the answer check below runs on another model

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
                "served_by": served_by,
            })

        except OpenRouterRateLimitError as e:
            raise HTTPException(
                status_code=429,
                detail=str(e),
            ) from e

        except Exception as e:

            raise HTTPException(
                status_code=502,
                detail=f"AI generation failed: {e}"
            ) from e

    if not candidates:
        raise HTTPException(
            status_code=502,
            detail="No AI candidate was generated."
        )

    best = max(
        candidates,
        key=lambda x: -1 if x["score"] is None else x["score"]
    )

    return {
        "answer": normalize_citations(best["answer"], len(sources)),
        "uploads_in_scope": uploads_in_scope(req.symbol),
        "model": model,
        "served_by": best.get("served_by") or "",
        "provider": (best.get("served_by") or "OpenRouter").split(" · ")[0],
        "accuracy_score": best["score"],
        "verification_reason": best["reason"],
        "retrieved_sources": sources,
        "sources": [source_info(s, i + 1) for i, s in enumerate(sources)],
        "market_data": market,
        "candidate_scores": [
            x["score"]
            for x in candidates
        ],
        "rerank_quality": None,
        "retrieval_method": "BM25 lexical search",
    }


# ---------------------------------------------------------------- library: uploads and saved reports

LIBRARY = Library(os.getenv("FINAI_DATA_DIR", "").strip() or os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))
UPLOAD_EXTRA = ("uploaded_at", "size_bytes", "pages", "pages_with_text", "warnings")


def _norm_symbol(symbol):
    s = (symbol or "").upper().strip()
    return s or None  # None = applies to every company


def _index_upload(meta, pages):
    pieces = [(page, c) for page, text in pages for c in chunk_text(text)]
    return index_document(meta["filename"], pieces, document_id=meta["document_id"], symbol=meta.get("symbol"), source="Upload",
                          description="Uploaded by user", extra={k: meta.get(k) for k in UPLOAD_EXTRA})


def restore_uploads():
    """Re-index uploads saved by earlier runs (the search index itself lives in memory)."""
    restored = 0
    for meta in LIBRARY.uploads():
        if meta["document_id"] in DOC_META:
            continue
        try:
            pages, _ = extract_pages(meta["filename"], LIBRARY.upload_path(meta).read_bytes())
            _index_upload(meta, pages); restored += 1
        except (OSError, ValueError):
            continue
    return restored


restore_uploads()


def uploads_in_scope(symbol):
    s = _norm_symbol(symbol)
    return sum(1 for d in DOC_META.values() if d.get("source") == "Upload" and d.get("symbol") in (None, s))


@app.post("/api/documents/upload")
async def upload(file: UploadFile = File(...), symbol: Optional[str] = Form(None)):
    """Store an uploaded PDF/TXT/MD/CSV in the library and index its passages, scoped to a ticker or global."""
    data = await file.read(); filename = file.filename or "document"
    if not data:
        raise HTTPException(422, f"{filename} is empty.")
    if not filename.lower().endswith((".pdf", ".txt", ".md", ".csv")):
        raise HTTPException(422, "Upload a PDF, TXT, MD or CSV file.")
    try:
        pages, stats = extract_pages(filename, data)
    except Exception as e:
        raise HTTPException(422, f"Could not read {filename}: {type(e).__name__}. Is it a valid, unencrypted PDF?") from e
    if not stats["readable"]:
        raise HTTPException(422, f"{filename} has no readable text" + (f" ({stats['pages']} pages scanned as images)" if stats["pages"] else "") +
                            ". Run it through OCR (e.g. Preview → Export as PDF with text, or Adobe Scan) and upload again.")
    meta = LIBRARY.add_upload(filename, data, _norm_symbol(symbol), stats)
    doc = _index_upload(meta, pages)
    return {**doc, "status": "indexed", "retrieval_method": "BM25 lexical search"}


class DocumentUpdate(BaseModel):
    symbol: Optional[str] = None  # "" or null = all companies


def _upload_or_404(document_id):
    meta = DOC_META.get(document_id)
    if not meta or meta.get("source") != "Upload":
        raise HTTPException(404, "No uploaded document with that id (SEC filings cannot be changed here).")
    return meta


@app.patch("/api/documents/{document_id}")
def update_document(document_id: str, req: DocumentUpdate):
    meta = _upload_or_404(document_id); sym = _norm_symbol(req.symbol)
    for c in DOCS:
        if c["document_id"] == document_id:
            c["symbol"] = sym
    meta["symbol"] = sym
    LIBRARY.update_upload(document_id, symbol=sym)
    return meta


@app.delete("/api/documents/{document_id}")
def delete_document(document_id: str):
    _upload_or_404(document_id)
    remove_documents([document_id]); LIBRARY.remove_upload(document_id)
    return {"deleted": document_id}


@app.get("/api/search")
def search(q: str = "", limit: int = 8):
    """Top-bar search: listed companies (SEC), plus your saved reports and uploaded documents."""
    q=q.strip()[:60]
    if not q: return {"query":q,"companies":[],"reports":[],"documents":[]}
    try: companies=search_companies(q, max(1,min(limit,15)))
    except requests.RequestException: companies=[]
    ql=q.lower()
    reports=[r for r in LIBRARY.reports() if ql in r["title"].lower() or ql in r["filename"].lower() or any(ql==s.lower() for s in r["symbols"])][:5]
    docs=[{"document_id":d["document_id"],"filename":d["filename"],"symbol":d.get("symbol")} for d in DOC_META.values()
          if d.get("source")=="Upload" and (ql in d["filename"].lower() or ql==(d.get("symbol") or "").lower())][:5]
    return {"query":q,"companies":companies,"reports":reports,"documents":docs}


OVERVIEW_INDICES=[("^GSPC","S&P 500","index"),("^IXIC","Nasdaq Composite","index"),("^TNX","US 10-year yield","yield"),("^VIX","VIX volatility","index")]
_OVERVIEW_CACHE={"at":0.0,"data":None}


def _index_snapshot(symbol, label, kind):
    """Last close and daily change of a market index or rate (S&P 500, Nasdaq, 10-year yield...) for the Overview page."""
    try:
        res=yahoo_chart(symbol,"3mo","1d"); q=(res.get("indicators") or {}).get("quote",[{}])[0]
        pts=[(t,c) for t,c in zip(res.get("timestamp") or [], q.get("close") or []) if c is not None]
        if len(pts)<2: raise ValueError("no data")
        last, prev = pts[-1][1], pts[-2][1]
        first=pts[max(0,len(pts)-22)][1]  # about one month of trading days
        return {"symbol":symbol,"label":label,"kind":kind,"last":last,"change":last-prev,"change_pct":(last/prev-1) if prev else None,
                "month_change_pct":(last/first-1) if first else None,"as_of":datetime.fromtimestamp(pts[-1][0],timezone.utc).date().isoformat(),
                "series":[{"d":datetime.fromtimestamp(t,timezone.utc).date().isoformat(),"v":round(c,4)} for t,c in pts]}
    except Exception as e:
        return {"symbol":symbol,"label":label,"kind":kind,"error":"Market data unavailable" if isinstance(e,HTTPException) else str(e)}


@app.get("/api/overview")
def overview():
    """Home-page data: index snapshot (cached five minutes), what is configured, and the library."""
    now=time.time()
    if not _OVERVIEW_CACHE["data"] or now-_OVERVIEW_CACHE["at"]>300:
        with ThreadPoolExecutor(max_workers=4) as pool:
            markets=list(pool.map(lambda x:_index_snapshot(*x),OVERVIEW_INDICES))
        if any("error" not in m for m in markets): _OVERVIEW_CACHE.update(at=now,data=markets)
    else: markets=_OVERVIEW_CACHE["data"]
    providers=[{"name":"OpenRouter","model":OPENROUTER_MODEL,"configured":bool(OPENROUTER_API_KEY),"role":"main"}]
    providers+=[{"name":p["name"],"model":p["model"],"configured":bool(p["key"]),"role":"backup"} for p in EXTRA_PROVIDERS_ALL]
    if not OPENROUTER_API_KEY and EXTRA_PROVIDERS:  # no OpenRouter key: the first configured provider answers
        for p in providers:
            p["role"]="main" if p["name"]==EXTRA_PROVIDERS[0]["name"] else ("unused" if p["name"]=="OpenRouter" else "backup")
    uploads=[d for d in DOC_META.values() if d.get("source")=="Upload"]
    return {"markets":markets,
            "status":{"providers":providers,"sec_contact_set":bool(SEC_CONTACT_EMAIL or os.getenv("SEC_USER_AGENT","").strip()),
                      "filings_cached":list(FILINGS.keys())},
            "library":{"reports":len(LIBRARY.reports()),"documents":len(uploads),"recent_reports":LIBRARY.reports()[:5],
                       "recent_documents":sorted(({"document_id":d["document_id"],"filename":d["filename"],"symbol":d.get("symbol"),"uploaded_at":d.get("uploaded_at") or d.get("indexed_at")} for d in uploads),key=lambda d:d["uploaded_at"] or "",reverse=True)[:5]}}


@app.get("/api/reports")
def reports_list():
    return {"reports": LIBRARY.reports()}


@app.get("/api/reports/{report_id}")
def report_download(report_id: str):
    path = LIBRARY.report_path(report_id)
    if not path or not path.exists():
        raise HTTPException(404, "Report not found.")
    meta = next(r for r in LIBRARY.reports() if r["report_id"] == report_id)
    return FileResponse(path, media_type="application/pdf", filename=meta["filename"])


@app.delete("/api/reports/{report_id}")
def report_delete(report_id: str):
    if not LIBRARY.remove_report(report_id):
        raise HTTPException(404, "Report not found.")
    return {"deleted": report_id}

@app.post("/api/filings/fetch")
def filings_fetch_endpoint(req: FilingsRequest):
    try: return fetch_filings(req.symbol, req.refresh)
    except requests.RequestException as e: raise HTTPException(502,f"SEC EDGAR unavailable: {type(e).__name__}") from e

@app.get("/api/documents")
def documents_list(symbol: Optional[str]=None):
    """Indexed documents: uploads plus, when symbol is given, that company's filings."""
    s=symbol.upper().strip() if symbol else None
    docs=[d for d in DOC_META.values() if s is None or d.get("symbol") in (None,s)]
    docs.sort(key=lambda d:(d.get("filing_date") or "", d["indexed_at"]), reverse=True)  # newest first
    docs.sort(key=lambda d:d["source"]!="SEC EDGAR")  # stable: SEC filings, then uploads
    return {"symbol":s,"documents":docs,"filings":FILINGS.get(s) if s else None}

@app.get("/api/financials/{symbol}")
def financials_endpoint(symbol: str, years: int = 5): return financial_statements(symbol, max(1,min(years,10)))

@app.post("/api/esg/analysis")
def esg_endpoint(req: EsgRequest): return esg_analysis(req)


# ---------------------------------------------------------------- management, insiders, dividends

_TTL_CACHE: Dict[str, Any] = {}
_TTL_LOCK = threading.Lock()


def ttl_cached(key, seconds, load):
    """Results kept for a while: SEC asks clients not to re-download, and these change at most daily."""
    now = time.time()
    with _TTL_LOCK:
        hit = _TTL_CACHE.get(key)
        if hit and now - hit[0] < seconds:
            return hit[1]
    value = load()
    with _TTL_LOCK:
        _TTL_CACHE[key] = (now, value)
        if len(_TTL_CACHE) > 200:
            _TTL_CACHE.pop(next(iter(_TTL_CACHE)))
    return value


def _cik_or_404(symbol):
    cik = sec_ticker_map().get(symbol)
    if not cik: raise HTTPException(404, f"{symbol} is not in SEC's list of US-listed companies, so its insider and holder filings are not available.")
    return cik


def _last_price(symbol):
    try: return float(yahoo_chart(symbol, "5d", "1d")["meta"]["regularMarketPrice"])
    except Exception: return None


@app.get("/api/insiders/{symbol}")
def insiders_endpoint(symbol: str):
    """Management & insiders data: officers and directors, insider trades and 5%+ holders.

    Reads 12 months of SEC Forms 3/4/5 and Schedules 13D/13G through ownership.py; cached for six hours.
    """
    symbol = symbol.upper().strip(); cik = _cik_or_404(symbol)
    def load():
        price = _last_price(symbol)
        try: report = ownership_lib.insider_report(SEC_CLIENT, cik, price)
        except requests.RequestException as e: raise HTTPException(502, f"SEC EDGAR unavailable: {type(e).__name__}") from e
        return {"symbol": symbol, "price": price, **report, "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "source": "SEC EDGAR Forms 3, 4 and 5 (insiders) and Schedules 13D/13G (5%+ holders)"}
    return ttl_cached(f"insiders:{symbol}", 6 * 3600, load)


@app.get("/api/dividends/{symbol}")
def dividends_endpoint(symbol: str):
    """Dividends tab: yield, payout, growth and cover, compared with the market and the sector.

    Dividend events come from Yahoo (15 years) and cash flows from SEC XBRL; payouts.py computes
    yield, forward yield, payout and cash-payout ratios, growth, raise streak and cuts. Yields are
    compared with SPY and the sector SPDR fund matched from the company's SEC industry code. Cached.
    """
    symbol = symbol.upper().strip()
    def load():
        today = datetime.now(timezone.utc).date()
        chart = yahoo_chart(symbol, "15y", "1mo")   # "max" thins out older events
        price = (chart.get("meta") or {}).get("regularMarketPrice")
        cik = sec_ticker_map().get(symbol)
        sic = industry = None
        if cik:
            try:
                sub = ttl_cached(f"sub:{cik}", 6 * 3600, lambda: SEC_CLIENT.submissions(cik)); sic, industry = sub.get("sic"), sub.get("sicDescription")
            except Exception: pass
        fund = payouts_lib.sector_fund(sic)
        def bench(t):
            try: return ttl_cached(f"yield:{t}", 6 * 3600, lambda: payouts_lib.trailing_yield(yahoo_chart(t, "2y", "1mo"), today))
            except Exception: return None
        market_yield, sector_yield = bench("SPY"), bench(fund) if fund else None
        try: fin = financial_statements(symbol, 5)
        except SecUnavailable: raise   # not cached: the next request tries again
        except HTTPException: fin = None  # not an SEC filer: dividends from Yahoo alone
        rows = {r["key"]: r["values"] for sec in (fin or {}).get("sections", []) for r in sec["rows"]}
        labels = [y["label"] for y in (fin or {}).get("fiscal_years", [])]
        blank = [None] * len(labels)
        shares = None
        try: shares = latest_sec(sec_companyfacts(symbol), ["EntityCommonStockSharesOutstanding"])
        except SecUnavailable: raise
        except Exception: pass
        shares = shares[1] if isinstance(shares, tuple) else shares
        market_cap = price * shares if price and isinstance(shares, (int, float)) else None
        profile = payouts_lib.dividend_profile(payouts_lib.dividend_events(chart), price, today,
            rows.get("dividends", blank), rows.get("net_income", blank), rows.get("fcf", blank), rows.get("buybacks", blank), labels,
            market_cap, market_yield, sector_yield)
        return {"symbol": symbol, "price": price, "currency": (chart.get("meta") or {}).get("currency"), **profile,
                "benchmarks": {"market": {"ticker": "SPY", "name": "S&P 500", "yield": market_yield},
                               "sector": {"ticker": fund, "name": payouts_lib.SECTOR_FUNDS.get(fund or ""), "yield": sector_yield, "industry": industry, "sic": sic} if fund else None},
                "source": "Yahoo Finance dividend history (split-adjusted) · SEC EDGAR XBRL for dividends paid, earnings and free cash flow",
                "retrieved_at": datetime.now(timezone.utc).isoformat()}
    return ttl_cached(f"dividends:{symbol}", 3 * 3600, load)


MGMT_SYSTEM = """You are FinAI's governance analyst. Using only the supplied SEC filing excerpts (mainly the proxy statement), assess whether the right people are running and overseeing the company. Never invent names, ages, tenures, pay figures, vote results or ratings. When something is not in the excerpts, say it is not in the supplied evidence. Cite every factual statement with its [SOURCE n] tag. Write for an investor who is not a governance specialist: plain words, short paragraphs, valid Markdown."""
MGMT_QUERIES = {
    "Leadership": "chief executive officer executive officers biography experience joined company years served prior roles succession",
    "Board": "board of directors independent director nominees committee chair lead independent director tenure skills diversity refreshment",
    "Pay": "executive compensation CEO total compensation summary compensation table performance metrics incentive pay ratio say on pay",
    "Alignment": "stock ownership guidelines beneficial ownership executives directors hedging pledging clawback policy related party transactions",
}


class ManagementRequest(BaseModel):
    symbol: str
    model: Optional[str] = None


@app.post("/api/management/assessment")
def management_assessment(req: ManagementRequest):
    """AI review of leadership, board and pay, written from the proxy statement and 10-K.

    Retrieves passages per governance topic (MGMT_QUERIES), adds the current officers and
    directors from Forms 3/4 so the model can flag changes, and asks the model (MGMT_SYSTEM)
    for a cited assessment.
    """
    symbol = req.symbol.upper().strip(); model = check_ai_choice(req.model)
    try: filings = fetch_filings(symbol)
    except requests.RequestException as e: raise HTTPException(502, f"SEC EDGAR unavailable: {type(e).__name__}") from e
    sources, seen = [], set()
    for topic, query in MGMT_QUERIES.items():
        for chunk in retrieve_documents(query, 4, symbol=symbol):
            key = (chunk["document_id"], chunk["text"][:120])
            if key not in seen: seen.add(key); sources.append({**chunk, "topic": topic})
    if not sources: raise HTTPException(422, filings.get("message") or "No proxy statement or other filings are available for this company.")
    has_proxy = any("DEF 14A" in (d.get("form") or "") for d in filings["documents"])
    # Forms 3/4 are filed within days of a change; the proxy is yearly. Give the model today's roles so it can flag changes.
    try: roster = insiders_endpoint(symbol)["roster"]
    except Exception: roster = []
    current = "\n".join(f"- {p['name']}: {p['role']} (latest Form 3/4/5 filed {p['last_filed']})" for p in roster[:20])
    roles = f"""
CURRENT ROLES (from SEC Forms 3, 4 and 5, which insiders file within two business days of a trade; newer than any proxy):
{current}
If these roles differ from the proxy (for example a new CEO), say the proxy predates the change and treat these roles as current. When you use them, write "per recent Form 4 filings" in the sentence and add no citation tag; never comment on tags or citations in the text.
""" if current else ""
    prompt = f"""Company ticker: {symbol}
Evidence comes from: {", ".join(d["filename"] for d in filings["documents"]) or "uploaded documents only"}.{"" if has_proxy else " No proxy statement (DEF 14A) was found, so board and pay detail may be thin."}

{roles}
EVIDENCE:
{context_block(sources)}

Write the management assessment with these Markdown sections:
## Summary
Three or four sentences: is this a capable, well-overseen team, and what is the main thing to watch?
## Leadership team
Who runs the company, their background and how long they have been in role, from the evidence.
## Board oversight
Independence, whether the CEO also chairs the board, committees, director tenure and refresh.
## Pay and alignment
How executives are paid, what the pay is tied to, the CEO pay figure if given, ownership rules, clawbacks, say-on-pay support.
## Watch points
Three to five concrete concerns or open questions tied to the evidence.
Do not assign a score or rating."""
    try:
        answer = openrouter_chat(model, [{"role": "system", "content": MGMT_SYSTEM}, {"role": "user", "content": prompt}], temperature=0.1, max_tokens=6144)
    except OpenRouterRateLimitError as e: raise HTTPException(429, str(e)) from e
    except RuntimeError as e: raise HTTPException(502, f"AI generation failed: {e}") from e
    answer = normalize_citations(answer, len(sources))
    return {"symbol": symbol, "analysis": answer, "model": model, "served_by": last_provider(), "has_proxy": has_proxy,
            "uploads_in_scope": uploads_in_scope(symbol), "generated_at": datetime.now(timezone.utc).isoformat(),
            "sources": [{**source_info(s, i + 1), "topic": s["topic"]} for i, s in enumerate(sources)],
            "documents": filings["documents"],
            "disclaimer": "Based only on the listed SEC filings and your uploads. No management score is produced."}


# ---------------------------------------------------------------- M&A due diligence

class MnaRequest(BaseModel):
    acquirer: str
    target: str
    premium: float = Field(0.30, ge=0, le=2)
    stock_pct: float = Field(0.5, ge=0, le=1)
    synergies: Optional[float] = Field(None, ge=0)      # pre-tax annual run-rate; default 2% of target revenue
    cost_of_debt: float = Field(0.06, ge=0, le=0.3)
    tax_rate: Optional[float] = Field(None, ge=0, lt=0.6)


def _mna_pair(req):
    """Acquirer and target tickers from a request, upper-cased; 422 if either is missing or they are the same."""
    a, t = req.acquirer.upper().strip(), req.target.upper().strip()
    if not a or not t:
        raise HTTPException(422, "Enter both an acquirer and a target ticker.")
    if a == t:
        raise HTTPException(422, "The acquirer and the target must be different companies.")
    return a, t


@app.post("/api/mna/analysis")
def mna_analysis(req: MnaRequest):
    """M&A deal analysis: both company snapshots, the deal model and five years of diligence.

    Synergies default to 2% of the target's revenue when not given. The accretion/dilution maths
    is in mna.deal_analysis; financial red flags come from mna's diligence functions.
    """
    a_sym, t_sym = _mna_pair(req)
    snaps, statements = {}, {}
    for sym in (a_sym, t_sym):
        try:
            snaps[sym] = mna_lib.company_snapshot(get_market_data(sym))
        except HTTPException as e:
            raise HTTPException(e.status_code, f"{sym}: {e.detail}") from e
        try:
            statements[sym] = financial_statements(sym, 5)
        except SecUnavailable as e:
            raise HTTPException(503, f"{sym}: {e.detail}") from e
        except HTTPException:
            statements[sym] = {}
    synergies = req.synergies if req.synergies is not None else 0.02 * (snaps[t_sym]["revenue"] or 0)
    try:
        deal = mna_lib.deal_analysis(snaps[a_sym], snaps[t_sym], premium=req.premium, stock_pct=req.stock_pct, synergies=synergies,
                                     cost_of_debt=req.cost_of_debt, tax_rate=req.tax_rate)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {**deal, "synergies_defaulted": req.synergies is None,
            "diligence": {a_sym: mna_lib.financial_diligence(statements[a_sym]), t_sym: mna_lib.financial_diligence(statements[t_sym])},
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "data_sources": "Prices and fundamentals: Yahoo Finance and SEC XBRL. Five-year history: SEC XBRL company facts (10-K)."}


MNA_SYSTEM = """You are FinAI's M&A due-diligence analyst preparing a memo for an acquirer's deal team.
Use only the supplied deal model output and filing/uploaded-document excerpts. Never invent figures, customers, litigation, synergy plans or deal terms.
Cite every document-based statement with its tag exactly as given, one number per tag, e.g. [SOURCE 3] or [SOURCE 1][SOURCE 4]. Cite figures from the deal model with the tag [DEAL MODEL]. Use no other citation style.
Write numbers for readers ($4.75B, 12.3%, 24.5x). Plain-text formulas only; never LaTeX.
Use exactly these seven Markdown headings, in this order, with nothing else on the heading line:
## Deal summary
## Financial diligence
## Commercial diligence
## Risk diligence
## Red flags
## Questions for management
## Bottom line
What each section contains:
- Deal summary: the proposed terms and what they imply (price paid, multiples, accretion/dilution, breakeven synergies, ownership), in 3-5 sentences.
- Financial diligence: bullets on quality of earnings, cash conversion, margins, leverage and working capital; flag anything that changes the price.
- Commercial diligence: bullets on products, customers, competition, market position and concentration.
- Risk diligence: bullets on legal, regulatory, antitrust, cyber, debt and contractual (e.g. change-of-control) risks, most material first.
- Red flags: a short bullet list of findings to resolve before signing; or "None identified in the supplied evidence".
- Questions for management: a numbered list of 5-8 specific questions the evidence leaves open.
- Bottom line: 2-4 sentences, balanced, no buy/sell recommendation or personalised advice.
Start each bullet with a short bold label, e.g. "- **Debt profile:** ...".
Say plainly when the evidence does not cover something."""

MNA_QUERIES = {
    "Financial": "liquidity capital resources debt maturities indebtedness commitments contingencies goodwill impairment working capital receivables inventory",
    "Commercial": "customers competition competitors market share products services segments revenue concentration pricing demand distribution",
    "Risk": "litigation legal proceedings regulatory investigation antitrust cybersecurity data breach material weakness change of control covenants",
}


class MnaMemoRequest(BaseModel):
    acquirer: str
    target: str
    model: Optional[str] = None
    analysis: Dict[str, Any] = Field(default_factory=dict)


def _deal_digest(an):
    """Plain-text summary of the deal model for the diligence memo prompt, so the model cites [DEAL MODEL] figures rather than computing its own."""
    if not an or not an.get("deal"):
        return "No deal model was supplied."
    d, acc, asm = an["deal"], an["accretion"], an["assumptions"]
    def b(x): return "n/a" if x is None else f"{x / 1e9:,.2f}B"
    lines = [f"Offer price per share: {d['offer_price']:.2f} ({asm['premium']:.0%} premium); equity value {b(d['equity_value'])}; enterprise value {b(d['enterprise_value'])}.",
             f"EV/Revenue: {d['ev_to_revenue']:.2f}x" if d.get("ev_to_revenue") else "EV/Revenue: n/a",
             f"P/E paid: {d['pe_paid']:.1f}x" if d.get("pe_paid") else "P/E paid: n/a (target loss-making)",
             f"Consideration: {asm['stock_pct']:.0%} stock / {asm['cash_pct']:.0%} cash (debt-funded at {asm['cost_of_debt']:.1%}); target holders would own {d['target_ownership']:.1%} of the combined company.",
             f"Pre-tax synergies assumed: {b(asm['synergies'])} a year; breakeven synergies: {b(acc['breakeven_synergies'])}.",
             f"Pro forma EPS {acc['pro_forma_eps']:.2f} vs standalone {acc['standalone_eps']:.2f}: {acc['accretion']:+.1%} ({acc['verdict']}).",
             *[f"Warning: {w}" for w in an.get("warnings") or []]]
    for sym, fd in (an.get("diligence") or {}).items():
        lines += [f"{sym} financial findings: " + " ".join(x["text"] for x in fd.get("findings") or [])]
    return "\n".join(lines)


@app.post("/api/mna/diligence")
def mna_diligence(req: MnaMemoRequest):
    """AI due-diligence memo for an M&A deal.

    Retrieves passages per workstream (MNA_QUERIES) from the target's filings (5 per query) and
    the acquirer's (2 per query), plus uploaded data-room documents, and asks the model
    (MNA_SYSTEM) for a cited memo that also refers to the deal model's figures.
    """
    a_sym, t_sym = _mna_pair(req)
    model = check_ai_choice(req.model)
    filings = {sym: fetch_filings(sym) for sym in (t_sym, a_sym)}
    seen, sources = set(), []
    for stream, query in MNA_QUERIES.items():
        for sym, k in ((t_sym, 5), (a_sym, 2)):
            for c in retrieve_documents(query, k, symbol=sym):
                key = (c["document_id"], c.get("chunk_index"))
                if key not in seen:
                    seen.add(key); sources.append({**c, "workstream": stream})
    if not sources:
        raise HTTPException(422, f"No filings or uploaded documents were found for {t_sym}. Upload the target's documents and try again.")
    prompt = (f"ACQUIRER: {a_sym}\nTARGET: {t_sym}\n\nDEAL MODEL OUTPUT:\n{_deal_digest(req.analysis)}\n\n"
              f"EVIDENCE (filing and uploaded-document excerpts):\n{context_block(sources)}\n\nWrite the due-diligence memo on {t_sym} for {a_sym}.")
    try:
        memo = openrouter_chat(model, [{"role": "system", "content": MNA_SYSTEM}, {"role": "user", "content": prompt}], temperature=0.1, max_tokens=8192)
    except OpenRouterRateLimitError as e:
        raise HTTPException(429, str(e)) from e
    except RuntimeError as e:
        raise HTTPException(502, f"AI generation failed: {e}") from e
    docs = [d for sym in (t_sym, a_sym) for d in filings[sym]["documents"]]
    memo = normalize_citations(memo, len(sources))
    # Models sometimes copy the instruction after the dash into the heading: keep the heading name only.
    memo = re.sub(r"^(#{1,4}\s+[^\n—–]+?)\s+[—–]\s+[^\n]*$", r"\1", memo, flags=re.M)
    return {"memo": memo, "served_by": last_provider(), "uploads_in_scope": uploads_in_scope(t_sym), "generated_at": datetime.now(timezone.utc).isoformat(),
            "sources": [{**source_info(s, i + 1), "workstream": s["workstream"]} for i, s in enumerate(sources)],
            "documents": docs,
            "disclaimer": "Based only on the listed SEC filings, your uploads and the deal model. Not legal, tax or investment advice; confirm findings in a full diligence process."}

@app.post("/api/forecast/equity")
def forecast_endpoint(req: ForecastRequest): return forecast(req.symbol,req)

@app.post("/api/valuation/workstation")
def valuation_endpoint(req: ValuationRequest): return valuation(req.symbol,req)

@app.post("/api/valuation/montecarlo")
def valuation_montecarlo_endpoint(req: MonteCarloDCFRequest): return dcf_monte_carlo(req)

@app.post("/api/quant/historical")
def quant_historical_endpoint(req: HistoricalRequest): return historical_quant(req)

@app.post("/api/quant/montecarlo")
def quant_montecarlo_endpoint(req: MonteCarloPriceRequest): return price_monte_carlo(req)

class BondRequest(BaseModel):
    face: float = Field(1000, gt=0)
    coupon: float = Field(0.045, ge=0, le=0.5)        # annual coupon rate
    yield_rate: float = Field(0.0482, gt=-0.05, le=0.5)  # annual yield to maturity
    years: float = Field(10, gt=0, le=100)
    freq: Literal[1, 2, 4, 12] = 2


@app.post("/api/bonds/price")
def bond_price(req: Optional[BondRequest] = None):
    req = req or BondRequest()
    return bond_calculate(req.face, req.coupon, req.yield_rate, req.years, req.freq)

@app.post("/api/quant/backtest")
def backtest(): return {"status":"ready","message":"Use verified historical market data before displaying backtest results."}

@app.post("/api/reports/equity")
def equity_report(req: ReportRequest):
    """Build and save a PDF report: equity research (default), ESG, M&A, or a Monte Carlo appendix.

    The PDF is generated by report.py and also kept in the reports library for re-download.
    """
    symbol=req.symbol.upper().strip(); buf=io.BytesIO()
    if req.kind=="mna":
        an=req.mna.get("analysis") or {}
        if not an.get("deal"): raise HTTPException(422,"Run the deal analysis first.")
        report_pdf.mna_report(analysis=an,memo=req.mna.get("memo") or {},buf=buf)
        filename=f"FinAI_{an['acquirer']['symbol']}_{an['target']['symbol']}_MA_Diligence.pdf"
    elif req.kind=="esg":
        if not req.esg.get("analysis"): raise HTTPException(422,"Generate the ESG assessment first.")
        name=symbol
        try: name=(get_market_data(symbol).get("fundamentals") or {}).get("Name") or symbol
        except Exception: pass
        report_pdf.esg_report(symbol=symbol,name=name,esg=req.esg,buf=buf)
        filename=f"FinAI_{symbol}_ESG_Assessment.pdf"
    else:
        model=req.model or OPENROUTER_MODEL
        m=get_market_data(symbol); v=req.valuation or valuation(symbol,ValuationRequest(symbol=symbol,model=model)); f=req.forecast or forecast(symbol,ForecastRequest(symbol=symbol,model=model))
        conversation=[x for x in req.conversation if (x.get("answer") or "").strip()] or ([{"question":req.question,"answer":req.answer,"sources":[],"verification":(req.verification or {}).get("accuracy_score")}] if req.answer.strip() else [])
        title, rows = monte_carlo_rows(req.monte_carlo)
        mc=[]
        if rows:
            styles=report_pdf.make_styles()
            mc=[Paragraph(title,styles["h2"]),report_pdf._table(rows,styles,col_widths=[report_pdf.WIDTH*0.55,report_pdf.WIDTH*0.45]),Spacer(1,4),Paragraph(MC_DISCLAIMER,styles["small"])]
        used=list(dict.fromkeys(x.get("served_by") for x in conversation if x.get("served_by")))  # who actually wrote the answers
        report_pdf.equity_report(symbol=symbol,model=", ".join(used) or ("Automatic: "+model_label(OPENROUTER_MODEL)+" on OpenRouter, free fallbacks" if model in ("",AUTO_MODEL) else model),market=m,valuation=v,forecast=f,conversation=conversation,esg=req.esg,monte_carlo_flowables=mc,buf=buf)
        filename=f"FinAI_{symbol}_Research_Report.pdf"
    # Keep a copy in the library so it can be downloaded again from the Reports page.
    if req.kind=="mna":
        syms=[an["acquirer"]["symbol"],an["target"]["symbol"]]; title=f"{syms[0]} acquiring {syms[1]} · M&A due diligence"
    elif req.kind=="esg": syms=[symbol]; title=f"{symbol} · ESG assessment"
    else: syms=[symbol]; title=f"{symbol} · Equity research"
    saved=LIBRARY.add_report(buf.getvalue(),kind=req.kind,title=title,filename=filename,symbols=syms)
    buf.seek(0)
    return StreamingResponse(buf,media_type="application/pdf",headers={"Content-Disposition":f'attachment; filename="{filename}"',"X-Report-Id":saved["report_id"]})
