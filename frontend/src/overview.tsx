// Overview (home) page and the top-bar search.
import React, { useEffect, useMemo, useRef, useState } from "react";
import { Area, AreaChart, ResponsiveContainer, Tooltip, YAxis } from "recharts";
import {
  ArrowDownRight, ArrowRight, ArrowUpRight, BarChart3, Building2, CheckCircle2, CircleAlert,
  Download, FileText, Library, Search, TrendingUp,
} from "lucide-react";
import { requestOpen } from "./store";
import { refreshLibrary, useLibrary } from "./library";
import { InView, TOOLTIP } from "./live";


const API = (import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : "")).replace(/\/+$/, "");

type Company = { ticker: string; name: string };
type Found = { companies: Company[]; reports: any[]; documents: any[] };

/** Debounced /api/search; stale responses are dropped. */
export function useSearch(q: string): Found & { loading: boolean } {
  const [res, setRes] = useState<Found>({ companies: [], reports: [], documents: [] });
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    const query = q.trim();
    if (!query) { setRes({ companies: [], reports: [], documents: [] }); return; }
    const ctl = new AbortController();
    setLoading(true);
    const t = setTimeout(() => {
      fetch(`${API}/api/search?q=${encodeURIComponent(query)}`, { signal: ctl.signal }).then(r => r.json())
        .then(d => setRes({ companies: d.companies || [], reports: d.reports || [], documents: d.documents || [] }))
        .catch(() => {}).finally(() => !ctl.signal.aborted && setLoading(false));
    }, 180);
    return () => { clearTimeout(t); ctl.abort(); };
  }, [q]);
  return { ...res, loading };
}

const looksLikeTicker = (q: string) => /^[A-Za-z]{1,5}([.\-][A-Za-z]{1,2})?$/.test(q.trim());

// ---------------------------------------------------------------- top-bar search

type Tool = { title: string; sub: string; page: string; tab?: string; words: string };
const TOOLS: Tool[] = [
  { title: "AI Equity Research", sub: "Ask the AI about a company, with cited filings", page: "Equity", words: "ai analyst chat ask question research filings 10-k risk" },
  { title: "Financial statements", sub: "AI Equity Research → Financials", page: "Equity", tab: "financials", words: "income statement balance sheet cash flow revenue margin" },
  { title: "Financial health", sub: "AI Equity Research → Financials & health", page: "Equity", tab: "financials", words: "financial health balance sheet debt cash liquidity current ratio runway leverage solvency" },
  { title: "Dividends", sub: "AI Equity Research → Dividends", page: "Equity", tab: "dividends", words: "dividend yield payout income shareholder payments buyback" },
  { title: "Management & insiders", sub: "AI Equity Research → Management & insiders", page: "Equity", tab: "management", words: "management board directors ceo executives insider transactions buying selling form 4 ownership shareholders holders 13g" },
  { title: "Five-year forecast", sub: "AI Equity Research → Forecast", page: "Equity", tab: "forecast", words: "forecast outlook scenario projection" },
  { title: "ESG assessment", sub: "AI Equity Research → ESG", page: "Equity", tab: "esg", words: "esg environmental social governance sustainability climate" },
  { title: "SEC filings", sub: "AI Equity Research → Documents", page: "Equity", tab: "documents", words: "documents filings sec edgar 10-k 10-q 8-k proxy" },
  { title: "Valuation Workstation", sub: "DCF, WACC, exit multiple, sensitivity and Monte Carlo value range", page: "Valuation", words: "valuation dcf wacc capm fair value intrinsic monte carlo sensitivity price target" },
  { title: "Quant Factor Lab", sub: "Past returns, volatility, drawdowns and simulated price paths", page: "Quant", words: "quant factor monte carlo simulation volatility returns drawdown risk sharpe beta paths" },
  { title: "M&A Due Diligence", sub: "Accretion/dilution, synergies and an AI diligence memo", page: "M&A", words: "m&a merger acquisition deal accretion dilution synergies diligence takeover" },
  { title: "Bond Analytics", sub: "Price, yield, duration and convexity of a bond", page: "Bonds", words: "bond fixed income yield duration convexity coupon treasury rates" },
  { title: "Reports & documents", sub: "Saved PDFs and your uploaded documents", page: "Reports", words: "reports library pdf download uploads documents saved" },
  { title: "Overview", sub: "Home: markets and where to start", page: "Dashboard", words: "home overview dashboard markets" },
];

type Item = { key: string; group: string; title: React.ReactNode; sub?: string; icon: React.ReactNode; run: () => void };

export function TopSearch() {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const found = useSearch(q);

  useEffect(() => {  // ⌘K / Ctrl+K or "/" focuses the search from anywhere
    const onKey = (e: KeyboardEvent) => {
      const typing = /input|textarea|select/i.test((e.target as HTMLElement)?.tagName) || (e.target as HTMLElement)?.isContentEditable;
      if ((e.key === "k" && (e.metaKey || e.ctrlKey)) || (e.key === "/" && !typing)) { e.preventDefault(); input.current?.focus(); setOpen(true); }
    };
    const onClick = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    window.addEventListener("keydown", onKey); window.addEventListener("mousedown", onClick);
    return () => { window.removeEventListener("keydown", onKey); window.removeEventListener("mousedown", onClick); };
  }, []);

  const items: Item[] = useMemo(() => {
    const query = q.trim(), ql = query.toLowerCase();
    if (!query) return [];
    const companies: Item[] = [], tools: Item[] = [], rest: Item[] = [];
    const done = () => { setQ(""); setOpen(false); input.current?.blur(); };
    let out = companies;
    for (const c of found.companies) out.push({ key: "c" + c.ticker, group: "Companies", icon: <Building2 size={14} />,
      title: <><b className="ts-ticker">{c.ticker}</b> {c.name}</>, sub: "Open in AI Equity Research",
      run: () => { requestOpen("Equity", { symbol: c.ticker }); done(); } });
    const exact = found.companies.some(c => c.ticker === query.toUpperCase().replace(".", "-"));
    if (!exact && looksLikeTicker(query) && !found.loading && (!found.companies.length || query.length <= 5) && !/\s/.test(query))
      out.push({ key: "raw", group: "Companies", icon: <Building2 size={14} />, title: <>Open <b className="ts-ticker">{query.toUpperCase()}</b> as a ticker</>,
        sub: "For symbols not on the SEC list (e.g. non-US listings on Yahoo Finance)", run: () => { requestOpen("Equity", { symbol: query }); done(); } });
    const words = ql.split(/\s+/);
    out = tools;
    for (const t of TOOLS) if (words.every(w => (t.title + " " + t.words).toLowerCase().includes(w)))
      out.push({ key: "t" + t.title, group: "Tools", icon: <ArrowRight size={14} />, title: t.title, sub: t.sub,
        run: () => { requestOpen(t.page, { tab: t.tab }); done(); } });
    out = rest;
    for (const r of found.reports) out.push({ key: "r" + r.report_id, group: "Your reports", icon: <Download size={14} />, title: r.title,
      sub: `Saved ${new Date(r.created_at).toLocaleDateString()} · download PDF`, run: () => { window.open(`${API}/api/reports/${r.report_id}`, "_blank"); done(); } });
    for (const d of found.documents) out.push({ key: "d" + d.document_id, group: "Your documents", icon: <FileText size={14} />, title: d.filename,
      sub: d.symbol ? `Searched for ${d.symbol}` : "Searched for every company", run: () => { requestOpen("Reports"); done(); } });
    // A query that names a tool ("dcf", "esg", "bond") lists the tool first, unless it is exactly a company's ticker.
    const namesTool = TOOLS.some(t => (t.title + " " + t.words).toLowerCase().split(/[^a-z0-9&-]+/).includes(ql) || t.title.toLowerCase().startsWith(ql));
    return namesTool && !exact ? [...tools, ...companies, ...rest] : [...companies, ...tools, ...rest];
  }, [q, found]);

  useEffect(() => setActive(0), [q]);
  const pick = (i: number) => items[i]?.run();
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActive(a => Math.min(items.length - 1, a + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive(a => Math.max(0, a - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); pick(active); }
    else if (e.key === "Escape") { setOpen(false); input.current?.blur(); }
  };

  let lastGroup = "";
  return <div className="top-search" ref={box}>
    <Search />
    <input ref={input} value={q} placeholder="Search a company, ticker, tool or saved report…" aria-label="Search" role="combobox"
      aria-expanded={open && !!q.trim()} aria-controls="ts-list" aria-activedescendant={items[active] ? `ts-${items[active].key}` : undefined}
      onChange={e => { setQ(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)} onKeyDown={onKey} />
    {!q && <kbd className="ts-kbd">⌘K</kbd>}
    {open && q.trim() && <div className="ts-pop" id="ts-list" role="listbox">
      {items.length === 0 && <div className="ts-empty">{found.loading ? "Searching…" : `Nothing matches “${q.trim()}”. Try a ticker (NVDA), a company name, or a tool such as “DCF” or “bond”.`}</div>}
      {items.map((it, i) => {
        const head = it.group !== lastGroup ? <div className="ts-group" key={"g" + it.group}>{it.group}</div> : null;
        lastGroup = it.group;
        return <React.Fragment key={it.key}>{head}
          <button id={`ts-${it.key}`} role="option" aria-selected={i === active} className={i === active ? "ts-item active" : "ts-item"}
            onMouseEnter={() => setActive(i)} onMouseDown={e => e.preventDefault()} onClick={() => pick(i)}>
            <span className="ts-icon">{it.icon}</span><span className="ts-text"><span>{it.title}</span>{it.sub && <small>{it.sub}</small>}</span>
            {i === active && <span className="ts-enter">↵</span>}
          </button></React.Fragment>;
      })}
      <div className="ts-foot"><span>↑↓ to move · ↵ to open · esc to close</span></div>
    </div>}
  </div>;
}

// ---------------------------------------------------------------- overview page

const POPULAR = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "JPM", "KO", "TSLA"];

const TASKS = [
  { q: "What do the filings say about a company?", tool: "AI Equity Research", what: "Ask in plain English. Answers cite the exact 10-K, 10-Q or 8-K passage.", page: "Equity" },
  { q: "What is this stock worth?", tool: "Valuation Workstation", what: "DCF and exit-multiple value per share, with a Monte Carlo range of outcomes.", page: "Valuation" },
  { q: "How risky is it, and where could the price go?", tool: "Quant Factor Lab", what: "Past returns, volatility and drawdowns, plus thousands of simulated price paths.", page: "Quant", I: BarChart3 },
  { q: "Should one company buy another?", tool: "M&A Due Diligence", what: "EPS accretion or dilution, break-even synergies and an AI diligence memo.", page: "M&A" },
  { q: "How exposed is a bond to interest rates?", tool: "Bond Analytics", what: "Price, yield, duration and convexity, and how the price moves as rates change.", page: "Bonds" },
  { q: "How does it score on ESG?", tool: "AI Equity Research → ESG", what: "Environmental, social and governance findings drawn from its filings.", page: "Equity", tab: "esg" },
];

const fmtLevel = (m: any) => m.kind === "yield" ? `${m.last.toFixed(2)}%` : m.last.toLocaleString(undefined, { maximumFractionDigits: 2, minimumFractionDigits: 2 });
const fmtPct = (x: number | null | undefined) => x == null ? "—" : `${x >= 0 ? "+" : ""}${(x * 100).toFixed(2)}%`;

function MarketTile({ m }: { m: any }) {
  if (m.error) return <div className="ov-tile ov-tile-err"><span className="ov-tile-label">{m.label}</span><b>—</b><small>{m.error}</small></div>;
  const up = (m.change ?? 0) >= 0;
  const Arrow = up ? ArrowUpRight : ArrowDownRight;
  const change = m.kind === "yield" ? `${up ? "+" : ""}${(m.change * 100).toFixed(0)} bp` : fmtPct(m.change_pct);
  const lo = Math.min(...m.series.map((p: any) => p.v)), hi = Math.max(...m.series.map((p: any) => p.v));
  const id = "ovg" + m.symbol.replace(/\W/g, "");
  return <div className="ov-tile">
    <div className="ov-tile-top"><span className="ov-tile-label">{m.label}</span><span className={`ov-chg ${up ? "up" : "down"}`}><Arrow size={12} />{change}</span></div>
    <b className="ov-level">{fmtLevel(m)}</b>
    <div className="ov-spark"><InView><ResponsiveContainer width="100%" height="100%">
      <AreaChart data={m.series} margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
        <defs><linearGradient id={id} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#f43f5e" stopOpacity={0.28} /><stop offset="100%" stopColor="#f43f5e" stopOpacity={0} /></linearGradient></defs>
        <YAxis hide domain={[lo - (hi - lo) * 0.08, hi + (hi - lo) * 0.08]} />
        <Tooltip {...TOOLTIP} formatter={(v: any) => [m.kind === "yield" ? `${Number(v).toFixed(2)}%` : Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 }), m.label]} labelFormatter={(_l: any, p: any) => p?.[0]?.payload?.d || ""} />
        <Area type="monotone" dataKey="v" stroke="#f43f5e" strokeWidth={1.6} fill={`url(#${id})`} isAnimationActive animationDuration={900} dot={false} activeDot={{ r: 3.5, stroke: "#0b0b0e", strokeWidth: 2 }} />
      </AreaChart></ResponsiveContainer></InView></div>
    <small className="ov-tile-foot">1 month {m.kind === "yield" ? `${m.month_change_pct >= 0 ? "+" : ""}${((m.series.at(-1).v - m.series[Math.max(0, m.series.length - 22)].v) * 100).toFixed(0)} bp` : fmtPct(m.month_change_pct)} · 3-month chart</small>
  </div>;
}

export function CompanyStart({ popular = POPULAR }: { popular?: string[] } = {}) {
  const [q, setQ] = useState("");
  const [focus, setFocus] = useState(false);
  const found = useSearch(q);
  const go = (t: string) => { if (t.trim()) { requestOpen("Equity", { symbol: t }); setQ(""); } };
  const best = found.companies[0]?.ticker || (looksLikeTicker(q) ? q.toUpperCase() : "");
  return <div className="ov-start">
    <div className="ov-start-box">
      <Search size={18} />
      <input value={q} onChange={e => setQ(e.target.value)} onFocus={() => setFocus(true)} onBlur={() => setTimeout(() => setFocus(false), 150)}
        onKeyDown={e => e.key === "Enter" && go(best)} placeholder="Type a company or ticker, e.g. Nvidia or NVDA" aria-label="Company or ticker" />
      <button className="primary" disabled={!best} onClick={() => go(best)}>Research{best ? ` ${best}` : ""} <ArrowRight size={15} /></button>
      {focus && q.trim() && found.companies.length > 0 && <div className="ov-suggest">{found.companies.slice(0, 6).map(c =>
        <button key={c.ticker} onMouseDown={e => e.preventDefault()} onClick={() => go(c.ticker)}><b className="ts-ticker">{c.ticker}</b>{c.name}</button>)}</div>}
    </div>
    <div className="ov-popular"><span>Popular:</span>{popular.map(t => <button key={t} onClick={() => go(t)}>{t}</button>)}</div>
  </div>;
}

function StatusRow({ ok, warn, label, detail }: { ok: boolean; warn?: boolean; label: string; detail: React.ReactNode }) {
  return <li className={ok ? "ok" : warn ? "warn" : "bad"}>
    {ok ? <CheckCircle2 size={15} /> : <CircleAlert size={15} />}
    <div><b>{label}</b><span>{detail}</span></div>
    <em>{ok ? "Ready" : warn ? "Optional" : "Needs setup"}</em>
  </li>;
}

export function Overview({ go, Head }: { go: (p: string) => void; Head: any }) {
  const [data, setData] = useState<any>(null);
  const [err, setErr] = useState("");
  const lib = useLibrary();
  useEffect(() => {
    fetch(API + "/api/overview").then(r => r.json()).then(setData).catch(() => setErr("Could not reach the backend on port 8000. Start it, then refresh."));
    refreshLibrary();
  }, []);
  const providers: any[] = data?.status?.providers || [];
  const main = providers.find(p => p.role === "main");
  const backups = providers.filter(p => p.role === "backup" && p.configured);
  const marketsOk = data?.markets?.some((m: any) => !m.error);
  const asOf = data?.markets?.find((m: any) => m.as_of)?.as_of;

  return <div className="type-news">
    <Head eyebrow="WORKSPACE / OVERVIEW" title="FinAI Research Lab"
      description="Research any US-listed company from its live market data and SEC filings: ask the AI with cited sources, value it, simulate its price, test a takeover, or price a bond." />

    <section className="card ov-hero">
      <div className="ov-hero-copy"><span className="eyebrow">START HERE</span><h2>Which company are you looking at?</h2>
        <p>Pick a company to load its price, financials and latest filings into AI Equity Research. You can then carry it into every other tool.</p></div>
      <CompanyStart />
    </section>

    {err && <div className="error-box">{err}</div>}

    <section className="ov-section">
      <div className="ov-section-head"><h3>Markets today</h3><span>{asOf ? `Yahoo Finance · close of ${new Date(asOf).toLocaleDateString(undefined, { dateStyle: "medium" })} · delayed` : "Yahoo Finance"}</span></div>
      <div className="ov-markets">{data ? data.markets.map((m: any) => <MarketTile key={m.symbol} m={m} />)
        : [0, 1, 2, 3].map(i => <div key={i} className="ov-tile ov-skel" />)}</div>
    </section>

    <section className="ov-section">
      <div className="ov-section-head"><h3>What do you want to find out?</h3><span>Each question opens the tool that answers it</span></div>
      <div className="ov-tasks">{TASKS.map(t => <button key={t.q} className="ov-task" onClick={() => t.tab ? requestOpen(t.page, { tab: t.tab }) : go(t.page)}>
        <span className="ov-task-body"><b>{t.q}</b><small>{t.what}</small><em>{t.tool} <ArrowRight size={12} /></em></span>
      </button>)}</div>
    </section>

    <div className="ov-bottom">
      <section className="card panel ov-recent">
        <div className="ov-section-head"><h3><Library size={15} /> Recent work</h3><button className="link-btn" onClick={() => go("Reports")}>Open library <ArrowRight size={12} /></button></div>
        {lib.reports.length === 0 && lib.uploads.length === 0 ? <div className="lib-empty">Nothing yet. Reports you download and documents you upload are saved here automatically.</div> : <ul>
          {lib.reports.slice(0, 4).map(r => <li key={r.report_id}><span className={`lib-badge k-${r.kind}`}>{r.kind === "mna" ? "M&A" : r.kind === "esg" ? "ESG" : "Equity"}</span>
            <div><b>{r.title}</b><small>{new Date(r.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}</small></div>
            <a className="icon-btn" href={`${API}/api/reports/${r.report_id}`} title="Download PDF"><Download size={14} /></a></li>)}
          {lib.uploads.slice(0, 3).map(d => <li key={d.document_id}><span className="lib-badge">Upload</span>
            <div><b>{d.filename}</b><small>{d.symbol ? `Searched for ${d.symbol}` : "Searched for every company"} · {d.chunks} passages</small></div>
            <button className="icon-btn" title="Manage in the library" onClick={() => go("Reports")}><ArrowRight size={14} /></button></li>)}
        </ul>}
      </section>

      <section className="card panel ov-status">
        <div className="ov-section-head"><h3><TrendingUp size={15} /> Setup</h3><span>What this copy of the app can use</span></div>
        {!data ? <div className="ov-skel" style={{ height: 150 }} /> : <ul>
          <StatusRow ok={!!main?.configured} label={`AI analyst (${main?.name || "OpenRouter"})`} detail={main?.configured ? (main.name === "OpenRouter" ? `Free model ${main.model}` : `Model ${main.model}`) : "Add OPENROUTER_API_KEY, GROQ_API_KEY or GEMINI_API_KEY to backend/.env and restart the backend."} />
          <StatusRow ok={backups.length > 0} warn label="Backup AI for rate limits" detail={backups.length ? `${backups.map(b => b.name).join(", ")}: used when ${main?.name || "the main provider"} is busy, and to check answers` : `Add a second key (${providers.filter(p => !p.configured && p.name !== main?.name).map(p => KEY_NAMES[p.name] || p.name).slice(0, 2).join(" or ") || "GROQ_API_KEY"}) to backend/.env so answers keep working when ${main?.name || "the main provider"} is busy, and are checked by a different model.`} />
          <StatusRow ok={!!marketsOk} label="Market data (Yahoo Finance)" detail={marketsOk ? "Live prices, delayed" : "Yahoo did not respond. Prices and charts may fail; try again shortly."} />
          <StatusRow ok={!!data.status.sec_contact_set} label="SEC filings (EDGAR)" detail={data.status.sec_contact_set ? "Contact email set, as SEC requires" : "Add SEC_CONTACT_EMAIL=you@example.com to backend/.env, or SEC may block filing downloads."} />
        </ul>}
      </section>
    </div>
  </div>;
}

// ---------------------------------------------------------------- sidebar AI status

const KEY_NAMES: Record<string, string> = { OpenRouter: "OPENROUTER_API_KEY", Groq: "GROQ_API_KEY", "Google Gemini": "GEMINI_API_KEY", Cerebras: "CEREBRAS_API_KEY" };

/** Live status of the AI providers, for the bottom of the sidebar. Rechecked every five minutes. */
export function AiStatus({ onOpen }: { onOpen: () => void }) {
  const [d, setD] = useState<any>(null);
  const [down, setDown] = useState(false);
  useEffect(() => {
    const load = () => fetch(API + "/api/models").then(r => r.json()).then(x => { setD(x); setDown(false); }).catch(() => setDown(true));
    load(); const t = setInterval(load, 300_000); return () => clearInterval(t);
  }, []);
  // The provider that answers first: OpenRouter when it has a key, otherwise the first other key.
  const primary: string | null = d ? (d.primary ?? (d.message ? null : "OpenRouter")) : null;
  const main = !!primary;
  const backups: string[] = (d?.extra_providers || []).map((p: any) => p.name).filter((n: string) => n !== primary);
  const names = [primary, ...backups].filter(Boolean) as string[];
  const state = down ? "bad" : !d ? "wait" : names.length ? (main && backups.length ? "ok" : "warn") : "bad";
  const title = down ? "Backend offline" : !d ? "Checking AI…" : !names.length ? "AI not set up" : "AI ready";
  const detail = down ? "Start the backend on port 8000"
    : !d ? "" : !names.length ? "Add an API key to backend/.env"
    : `${names.join(" + ")}${main && !backups.length ? " · no backup" : ""}`;
  const tip = d ? [primary === "OpenRouter" ? `OpenRouter: ${d.default_model}` : "OpenRouter: no key", ...(d.extra_providers || []).map((p: any) => `${p.name}: ${p.model} (${p.name === primary ? "main" : "backup"})`)].join("\n") + "\n\nClick for the setup check on Overview." : title;
  return <button className={`router-status ai-status ${state}`} onClick={onOpen} title={tip} aria-label={`${title}. ${detail}. Open setup check`}>
    <span className="dot" aria-hidden /><div><b>{title}</b><small>{detail}</small></div>
  </button>;
}
