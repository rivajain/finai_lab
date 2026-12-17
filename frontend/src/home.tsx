// Public home page (landing). Lives outside the app frame; "Open the lab" and the tool cards go into the app.
import React, { useEffect, useRef, useState } from "react";
import {
  Activity, ArrowRight, BarChart3, BriefcaseBusiness, Check, Coins, Database, FileSearch, FileText, HeartPulse, Landmark,
  Library, MessageSquareText, Minus, Pause, Play, Search, ShieldCheck, Sigma, Sparkles, TrendingUp, Users, X,
} from "lucide-react";
import { requestOpen } from "./store";
import { CompanyStart } from "./overview";
import { IncomeFlow } from "./flow";
import { fmtPct } from "./format";
import { CompanyLogo } from "./company-context";

const API = (import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : "")).replace(/\/+$/, "");
const MEDIA = `${import.meta.env.BASE_URL}media/`;
const reducedMotion = () => typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

// ---------------------------------------------------------------- hero: a recording of the real app

/** Chapter starts in workflow.mp4 (seconds). Re-time these if the recording is redone. */
const CHAPTERS = [
  { t: 0, label: "Pick a company" },
  { t: 6.3, label: "Check the numbers" },
  { t: 18.5, label: "Value it" },
  { t: 26, label: "Stress-test it" },
];

function WorkflowVideo() {
  const ref = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(0);
  useEffect(() => {
    const v = ref.current; if (!v) return;
    if (reducedMotion()) return; // poster only until the visitor presses play
    // play only while on screen
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) v.play().catch(() => {}); else v.pause(); }, { threshold: 0.25 });
    io.observe(v); return () => io.disconnect();
  }, []);
  const chapter = CHAPTERS.reduce((a, c, i) => (time >= c.t ? i : a), 0);
  const toggle = () => { const v = ref.current; if (!v) return; v.paused ? v.play().catch(() => {}) : v.pause(); };
  const seek = (t: number) => { const v = ref.current; if (!v) return; v.currentTime = t; v.play().catch(() => {}); };
  return <figure className="hp-video">
    <div className="hp-window">
      <div className="hp-chrome"><i /><i /><i /><span>Fin AI Research Lab · 30 seconds with NVIDIA, filmed in the real app</span></div>
      <div className="hp-video-frame">
        <video ref={ref} src={`${MEDIA}workflow.mp4`} poster={`${MEDIA}workflow-poster.jpg`} muted loop playsInline preload="metadata"
          onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onTimeUpdate={e => setTime(e.currentTarget.currentTime)}
          onLoadedMetadata={e => setDuration(e.currentTarget.duration)} onClick={toggle}
          aria-label="Screen recording: choosing NVIDIA, reading its financials and health check, running a valuation and a Monte Carlo price simulation" />
        <button className="hp-video-btn" onClick={toggle} aria-label={playing ? "Pause the walkthrough" : "Play the walkthrough"}>{playing ? <Pause size={14} /> : <Play size={14} />}</button>
      </div>
      <i className="hp-video-progress" style={{ width: duration ? `${(time / duration) * 100}%` : 0 }} />
    </div>
    <figcaption className="hp-chapters">{CHAPTERS.map((c, i) => <button key={c.label} className={i === chapter ? "on" : ""} onClick={() => seek(c.t)}>
      <span>{i + 1}</span>{c.label}</button>)}</figcaption>
  </figure>;
}

// ---------------------------------------------------------------- the research workflow, step by step

type Step = { id: string; I: any; t: string; where: string; page?: string; tab?: string; does: string; fns: string[]; get: string; data: string };
const WORKFLOW: Step[] = [
  { id: "pick", I: Search, t: "Pick a company", where: "Overview · ⌘K search · home page", page: "Dashboard",
    does: "Type a name or ticker, or tap a popular one. The company becomes the active company for the whole lab.",
    fns: ["Search every US-listed company by name or ticker", "Quick-select popular tickers", "Active-company card in the sidebar"],
    get: "Live price, today's move and market cap", data: "SEC company list · Yahoo Finance" },
  { id: "read", I: MessageSquareText, t: "Read the filings", where: "AI Equity Research → Overview, Documents", page: "Equity",
    does: "The latest 10-K, 10-Q, earnings release and proxy are downloaded for you. Ask the analyst anything about them.",
    fns: ["Automatic SEC filing download", "AI analyst with numbered citations", "A second model checks each answer", "Add your own PDFs"],
    get: "Answers that link to the exact passage", data: "SEC EDGAR filings · your uploads" },
  { id: "check", I: HeartPulse, t: "Check the numbers", where: "AI Equity Research → Financials & health, Dividends, Management", page: "Equity", tab: "financials",
    does: "See five years of statements, where each dollar of revenue goes, how strong the balance sheet is, the dividend record and insider trades.",
    fns: ["Income statement, cash flow and balance sheet", "Seven-point financial health check", "Revenue flow chart", "Dividend quality vs the market", "Officer and director trades"],
    get: "A clear picture of the business and its balance sheet", data: "SEC XBRL · Forms 3/4/5 · Yahoo dividends" },
  { id: "value", I: Activity, t: "Value it", where: "Valuation Workstation", page: "Valuation",
    does: "The model fills itself from reported figures and the live price. Change growth, margins or the discount rate and it recalculates.",
    fns: ["CAPM cost of equity and WACC", "Five-year DCF and exit P/E", "WACC × growth sensitivity grid", "Monte Carlo DCF range"],
    get: "Value per share and how far it is from the price", data: "SEC XBRL · Yahoo prices · 10-year Treasury yield" },
  { id: "stress", I: BarChart3, t: "Stress-test it", where: "Quant Factor Lab", page: "Quant",
    does: "Look at how the stock actually behaved, then simulate thousands of possible futures for its price.",
    fns: ["Returns, volatility, Sharpe ratio, drawdowns", "Beta against the S&P 500", "10,000 simulated price paths", "Chance of a loss, value at risk"],
    get: "A range of outcomes in plain English", data: "Yahoo Finance price history" },
  { id: "deal", I: BriefcaseBusiness, t: "Go further", where: "M&A Due Diligence · Bond Analytics", page: "M&A",
    does: "Test a takeover between two listed companies, or see how a bond's price reacts to interest rates.",
    fns: ["EPS accretion or dilution", "Break-even synergies and sensitivity", "AI diligence memo from the target's filings", "Bond duration and convexity"],
    get: "Deal economics and rate risk", data: "SEC filings · Yahoo prices" },
  { id: "report", I: FileText, t: "Write it up", where: "Reports", page: "Reports",
    does: "Download a formatted PDF of any analysis. Every report is saved so you can find it again.",
    fns: ["Equity, ESG, valuation and M&A PDFs", "Saved report library", "Your uploaded documents in one place"],
    get: "A report you can share", data: "Everything above" },
];

function Workflow({ launch }: { launch: (page?: string) => void }) {
  const [active, setActive] = useState(0);
  const [held, setHeld] = useState(false); // hover or focus stops the tour
  const [seen, setSeen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const io = new IntersectionObserver(([e]) => setSeen(e.isIntersecting), { threshold: 0.3 });
    if (box.current) io.observe(box.current); return () => io.disconnect();
  }, []);
  useEffect(() => {
    if (held || !seen || reducedMotion()) return;
    const t = setTimeout(() => setActive(a => (a + 1) % WORKFLOW.length), 3600);
    return () => clearTimeout(t);
  }, [active, held, seen]);
  const s = WORKFLOW[active];
  const open = (x: Step) => x.tab ? requestOpen("Equity", { tab: x.tab }) : launch(x.page);
  return <section className="hp-section" id="workflow">
    <h2>Your research, step by step</h2>
    <p className="hp-lead">Seven steps take you from a ticker to a finished report. Hover over any step to see what you can do there.</p>
    <div className={`hp-wf${seen ? " seen" : ""}`} ref={box} onMouseLeave={() => setHeld(false)}>
      <ol className="hp-wf-track" style={{ "--p": active / (WORKFLOW.length - 1) } as React.CSSProperties}>
        {WORKFLOW.map((x, i) => <li key={x.id} className={i === active ? "on" : i < active ? "done" : ""}>
          <button onMouseEnter={() => { setHeld(true); setActive(i); }} onFocus={() => { setHeld(true); setActive(i); }} onBlur={() => setHeld(false)}
            onClick={() => open(x)} aria-describedby="hp-wf-detail" aria-current={i === active ? "step" : undefined}>
            <span className="hp-wf-dot"><x.I size={17} /></span>
            <span className="hp-wf-n">Step {i + 1}</span><b>{x.t}</b>
          </button>
        </li>)}
      </ol>
      <div className="hp-wf-detail" id="hp-wf-detail" aria-live="polite" key={s.id}>
        <div className="hp-wf-main">
          <span className="hp-kicker">Step {active + 1} · {s.where}</span>
          <h3>{s.t}</h3>
          <p>{s.does}</p>
          <button className="link-btn" onClick={() => open(s)}>Open {s.where.split(/ [·→] /)[0]} <ArrowRight size={12} /></button>
        </div>
        <div className="hp-wf-fns"><span>What you can do</span><ul>{s.fns.map(f => <li key={f}>{f}</li>)}</ul></div>
        <dl className="hp-wf-meta"><div><dt>You get</dt><dd>{s.get}</dd></div><div><dt>Data</dt><dd>{s.data}</dd></div></dl>
      </div>
      {!held && seen && !reducedMotion() && <i className="hp-wf-timer" key={`t${active}`} />}
    </div>
  </section>;
}

// ---------------------------------------------------------------- inside one company, for the company you pick

const BUBBLES = [
  { s: "AAPL", name: "Apple" }, { s: "NVDA", name: "NVIDIA" }, { s: "COKE", name: "Coca-Cola Consolidated" }, { s: "AMZN", name: "Amazon" },
  { s: "GOOGL", name: "Alphabet" }, { s: "MSFT", name: "Microsoft" }, { s: "KO", name: "Coca-Cola" }, { s: "TSLA", name: "Tesla" },
];
// Resting spot (percent of the band), drift (px), size (px) and timing for each bubble, so they float out of step.
const SPOTS = [
  [8, 34, 26, 18, 86, 11], [22, 62, 20, 24, 96, 13], [35, 26, 24, 16, 72, 10], [48, 58, 18, 22, 90, 12.5],
  [61, 30, 26, 20, 80, 11.5], [73, 64, 22, 18, 74, 14], [84, 32, 20, 24, 92, 10.5], [93, 66, 16, 16, 70, 12],
];

const cache = new Map<string, Promise<any>>();
const load = (url: string) => {
  if (!cache.has(url)) cache.set(url, fetch(url).then(r => r.ok ? r.json() : Promise.reject(new Error(String(r.status)))).catch(e => { cache.delete(url); throw e; }));
  return cache.get(url)!;
};
/** Fetch once per URL for the whole page; `data` is null while loading. */
function useLoad(url: string) {
  const [st, setSt] = useState<{ url: string; data: any; error: boolean }>({ url, data: null, error: false });
  useEffect(() => {
    let live = true; setSt({ url, data: null, error: false });
    load(url).then(d => live && setSt({ url, data: d, error: false }), () => live && setSt({ url, data: null, error: true }));
    return () => { live = false; };
  }, [url]);
  return st.url === url ? st : { url, data: null, error: false };
}

function Bubbles({ value, onPick }: { value: string; onPick: (s: string) => void }) {
  return <div className="hp-bubbles" role="radiogroup" aria-label="Choose a company to explore">
    {BUBBLES.map((b, i) => {
      const [x, y, dx, dy, size, dur] = SPOTS[i];
      return <button key={b.s} role="radio" aria-checked={value === b.s} className={`hp-bubble${value === b.s ? " on" : ""}`} onClick={() => onPick(b.s)}
        title={`${b.name} (${b.s})`}
        style={{ left: `${x}%`, top: `${y}%`, "--dx": `${dx}px`, "--dy": `${dy}px`, "--size": `${size}px`, "--dur": `${dur}s`, "--delay": `${-i * 1.7}s` } as React.CSSProperties}>
        <span className="hp-bubble-in"><CompanyLogo symbol={b.s} name={b.name} size={Math.round(size * 0.62)} /></span>
        <small>{b.s}</small>
      </button>;
    })}
  </div>;
}

function InsideCompany() {
  const [sym, setSym] = useState("AAPL");
  const fin = useLoad(`${API}/api/financials/${sym}?years=5`);
  const div = useLoad(`${API}/api/dividends/${sym}`);
  const d = fin.data, dv = div.data;
  const label = BUBBLES.find(b => b.s === sym)?.name || sym;
  const name = label; // SEC names are often in capitals ("COCA COLA CO"); the bubble list has the familiar ones
  const checks: any[] = d?.health?.checks || [];
  const scored = checks.filter(c => c.ok !== null), passed = scored.filter(c => c.ok).length;
  const lead = checks.find(c => c.key === "debt_level" && c.ok !== null) || scored[0];
  const flow: any[] = d?.income_flow || [];
  const flowOk = flow.some(y => y.usable);
  const flowWhy = flow.length ? flow[flow.length - 1].reason : null;
  const openTab = (tab: string) => () => requestOpen("Equity", { symbol: sym, tab });
  const busy = (h: number, text = "") => <div className="hp-skel" style={{ height: h }}>{text}</div>;
  return <section className="hp-section" id="inside">
    <Bubbles value={sym} onPick={setSym} />
    <h2>Look inside a company</h2>
    <p className="hp-lead">Tap a logo above. See where its revenue goes, how strong its balance sheet is, how dependable its dividend is and what its insiders are doing, all live from SEC filings. Now showing <b className="hp-current">{name}</b>.</p>

    <div className="hp-flow">
      <div className="hp-flow-head">
        <div><span className="hp-kicker"><TrendingUp size={13} /> Where the money goes</span><b>How {name}'s revenue turns into profit</b></div>
        <button className="link-btn" onClick={openTab("financials")}>Open in Financials &amp; health <ArrowRight size={12} /></button>
      </div>
      {flowOk ? <IncomeFlow key={sym} flow={flow} currency={d.currency || "USD"} />
        : fin.error ? busy(200, "Couldn't load SEC figures. Is the backend running?")
        : d ? <p className="hp-insight-text hp-flow-na">{flowWhy || "The SEC figures needed for this chart aren't reported."}</p>
        : busy(260, `Loading ${sym} from SEC EDGAR…`)}
    </div>

    <div className="hp-insights">
      <button className="hp-insight" onClick={openTab("financials")}>
        <span className="hp-kicker"><HeartPulse size={13} /> Financial health</span>
        {scored.length ? <>
          <div className="hp-big-stat"><b>{passed}</b><span>of {scored.length} balance-sheet checks passed{checks.length > scored.length ? ` · ${checks.length - scored.length} n/a` : ""}</span></div>
          <ul className="hp-checks">{checks.map(c => <li key={c.key} className={c.ok === null ? "na" : c.ok ? "ok" : "bad"} title={c.detail}>
            {c.ok === null ? <Minus size={11} /> : c.ok ? <Check size={11} /> : <X size={11} />}<span>{c.label}</span></li>)}</ul>
          <small>{d.health?.note || (lead ? `${lead.detail}.` : "")}</small>
        </> : d ? <p className="hp-insight-text">{d.health?.note || "Not enough balance-sheet data reported to run the checks."}</p> : busy(150)}
        <em>Assets, liabilities, debt, cash runway <ArrowRight size={12} /></em>
      </button>

      <button className="hp-insight" onClick={openTab("dividends")}>
        <span className="hp-kicker"><Coins size={13} /> Dividend quality</span>
        {dv?.pays_dividend ? <>
          <div className="hp-big-stat"><b>{fmtPct(dv.yield, 2)}</b><span>yield, vs {fmtPct(dv.benchmarks?.market?.yield, 2)} for the S&amp;P 500{dv.benchmarks?.sector ? ` and ${fmtPct(dv.benchmarks.sector.yield, 2)} for ${dv.benchmarks.sector.name.toLowerCase()}` : ""}</span></div>
          <dl className="hp-mini">
            <div><dt>Growth, 5 yrs</dt><dd>{dv.growth?.["5y"] == null ? "—" : `${fmtPct(dv.growth["5y"], 1, true)} a year`}</dd></div>
            <div><dt>Raised</dt><dd>{dv.streak_years ? `${dv.streak_years}${dv.streak_at_least ? "+" : ""} yrs in a row` : "Not every year"}</dd></div>
            <div><dt>Paid out</dt><dd>{dv.payout_ratio == null ? "—" : `${fmtPct(dv.payout_ratio, 0)} of earnings`}</dd></div>
          </dl>
        </> : dv ? <p className="hp-insight-text">{name} pays no dividend. The S&amp;P 500 yields {fmtPct(dv.benchmarks?.market?.yield, 2)}{dv.benchmarks?.sector ? `, ${dv.benchmarks.sector.name.toLowerCase()} ${fmtPct(dv.benchmarks.sector.yield, 2)}` : ""}; the Dividends tab has the full comparison.</p>
          : div.error ? <p className="hp-insight-text">Couldn't load dividend history.</p> : busy(150)}
        <em>History, projection, cover by cash flow <ArrowRight size={12} /></em>
      </button>

      <button className="hp-insight" onClick={openTab("management")}>
        <span className="hp-kicker"><Users size={13} /> Management &amp; insiders</span>
        <div className="hp-big-stat"><b>12</b><span>months of {sym} officer and director trades, read from SEC Forms 3, 4 and 5</span></div>
        <ul className="hp-bullets">
          <li>Who runs {name} now, with the shares each person holds</li>
          <li>Open-market buys and sales, with pre-planned 10b5-1 sales flagged</li>
          <li>Shareholders above 5% from Schedules 13D and 13G</li>
          <li>A cited AI review of leadership, the board and pay from the proxy statement</li>
        </ul>
        <em>Leadership, trades, major holders <ArrowRight size={12} /></em>
      </button>
    </div>
  </section>;
}

const COMPARE: [string, string, string][] = [
  ["Read the latest annual report for risks", "Find the 10-K on EDGAR, read 100+ pages, copy quotes into notes", "Ask in plain English; every claim links to the exact passage in the filing"],
  ["Build a DCF valuation", "Key the statements into a spreadsheet, wire up CAPM, WACC and terminal value", "Filled from SEC-reported figures and the live price; change an assumption and it recalculates"],
  ["Check the balance sheet", "Pull current assets, debt and cash flow from three statements and work out the ratios", "A seven-point health checklist from the 10-K figures, marked n/a where a check doesn't apply"],
  ["Judge a dividend", "Collect years of payments, then work out growth, payout and yield by hand", "Yield against the S&P 500 and the sector, growth, years of increases, cover by free cash flow"],
  ["Follow insider trades", "Open Form 4 filings one at a time on EDGAR", "A year of officer and director buys and sales in one table, with pre-planned sales flagged"],
  ["See a range of outcomes", "One base case, maybe a bull and a bear", "10,000-run Monte Carlo on the DCF value and on the share price"],
  ["Test a takeover", "Build an accretion/dilution model from scratch", "EPS impact, break-even synergies and a sensitivity grid, plus an AI diligence memo from the target's filings"],
  ["Measure bond rate risk", "Price, duration and convexity formulas by hand", "Price, duration, convexity and the full price/yield curve for any plain bond"],
  ["Check what the AI wrote", "Re-read the sources yourself", "A second, independent model scores how well the evidence supports each answer"],
];

const TOOLS = [
  { I: MessageSquareText, t: "AI Equity Research", d: "Everything on one company in one place: live price, five years of financials, balance-sheet health, dividends, insider trades and the latest filings, plus an AI analyst that cites its sources.", page: "Equity" },
  { I: Activity, t: "Valuation Workstation", d: "CAPM, WACC, DCF and exit-multiple value per share, a WACC × growth sensitivity grid and a Monte Carlo value range.", page: "Valuation" },
  { I: BarChart3, t: "Quant Factor Lab", d: "Past returns, volatility, drawdowns and beta, then thousands of simulated price paths with plain-English percentiles.", page: "Quant" },
  { I: BriefcaseBusiness, t: "M&A Due Diligence", d: "Accretion or dilution, break-even synergies, premium × payment sensitivity and a diligence memo citing the target's filings.", page: "M&A" },
  { I: Landmark, t: "Bond Analytics", d: "Price, yield, Macaulay and modified duration, convexity, and how the price moves as rates change.", page: "Bonds" },
  { I: Library, t: "Reports & documents", d: "Every PDF you create is saved to download again. Upload your own documents and the AI reads them too.", page: "Reports" },
];

const STEPS = [
  { I: Database, t: "Live data, not a snapshot", d: "Prices come from Yahoo Finance. Reported financials come from SEC XBRL company facts. The latest 10-K, 10-Q, earnings 8-K and proxy, plus insider and 5% holder filings, are downloaded from EDGAR automatically." },
  { I: FileSearch, t: "Evidence first", d: "Filings and your uploads are split into passages. For each question a keyword search picks the passages that match best, and only those are given to the AI." },
  { I: ShieldCheck, t: "Cited, then checked", d: "The model must cite a numbered source for every claim. Each citation opens the filing at that passage. A second model then scores how well the evidence supports the answer." },
  { I: Sigma, t: "Maths without AI", d: "Valuation, Monte Carlo, M&A accretion and bond analytics are deterministic calculations you can audit. The AI never makes up a number in them." },
];

export function Home({ launch }: { launch: (page?: string) => void }) {
  const jump = (id: string) => (e: React.MouseEvent) => { e.preventDefault(); document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" }); };
  return <div className="hp">
    <header className="hp-nav">
      <a className="wordmark" href="#/" onClick={e => { e.preventDefault(); window.scrollTo({ top: 0, behavior: "smooth" }); }} aria-label="Fin AI Research Lab, home">
        <span className="wm-fin">Fin AI</span><i aria-hidden="true" /><span className="wm-lab">RESEARCH LAB</span></a>
      <nav aria-label="Home page sections">
        <a href="#inside" onClick={jump("inside")}>Inside a company</a>
        <a href="#workflow" onClick={jump("workflow")}>Workflow</a>
        <a href="#compare" onClick={jump("compare")}>Compare</a>
        <a href="#platform" onClick={jump("platform")}>Platform</a>
        <a href="#method" onClick={jump("method")}>How it works</a>
      </nav>
      <button className="primary hp-cta" onClick={() => launch()}>Open the lab <ArrowRight size={15} /></button>
    </header>

    <section className="hp-hero">
      <div className="hp-hero-copy">
        <span className="hp-eyebrow">AI-assisted equity research</span>
        <h1>From raw SEC filings to a view you can defend.</h1>
        <p>Pick any US-listed company. Fin AI Research Lab downloads its latest SEC filings, reported numbers and live price, then helps you value it, stress-test it and question it. Every AI answer links to the exact passage it came from, so you can check it in one click.</p>
        <div className="hp-actions">
          <button className="primary hp-big" onClick={() => launch()}>Open the research lab <ArrowRight size={16} /></button>
          <a className="secondary hp-big" href="#workflow" onClick={jump("workflow")}>See how it works</a>
        </div>
        <div className="hp-quick"><span>Or start with a company:</span>{["AAPL", "MSFT", "NVDA", "AMZN"].map(t =>
          <button key={t} onClick={() => requestOpen("Equity", { symbol: t })}>{t}</button>)}</div>
        <div className="hp-built"><span>Built on</span>
          <div><Landmark size={16} /><b>SEC EDGAR</b><small>Filings & XBRL facts</small></div>
          <div><TrendingUp size={16} /><b>Yahoo Finance</b><small>Prices & indices</small></div>
          <div><Sparkles size={16} /><b>Open-weight AI models</b><small>OpenRouter · Groq</small></div>
        </div>
      </div>
      <div className="hp-hero-art"><WorkflowVideo /></div>
    </section>

    <InsideCompany />

    <Workflow launch={launch} />

    <section className="hp-section" id="compare">
      <h2>Doing it by hand vs. in the lab</h2>
      <p className="hp-lead">The same analyst work, minus the hours of downloading, copying and re-typing.</p>
      <div className="hp-compare" role="table">
        <div className="hp-crow hp-chead" role="row"><span role="columnheader">Task</span><span role="columnheader">By hand</span><span role="columnheader">In Fin AI Research Lab</span></div>
        {COMPARE.map(([t, a, b]) => <div className="hp-crow" role="row" key={t}><span role="cell"><b>{t}</b></span><span role="cell">{a}</span><span role="cell" className="hp-us">{b}</span></div>)}
      </div>
    </section>

    <section className="hp-section" id="platform">
      <h2>Six tools, one company</h2>
      <p className="hp-lead">Choose a company once. It follows you from the filings to the valuation and the simulations.</p>
      <div className="hp-tools">{TOOLS.map(x => <button key={x.t} className="hp-tool" onClick={() => launch(x.page)}>
        <span className="hp-tool-icon"><x.I size={18} /></span><b>{x.t}</b><small>{x.d}</small><em>Open <ArrowRight size={12} /></em>
      </button>)}</div>
    </section>

    <section className="hp-section" id="method">
      <h2>How it works</h2>
      <p className="hp-lead">Built so you can check every number and every sentence.</p>
      <ol className="hp-steps">{STEPS.map((s, i) => <li key={s.t}><span className="hp-step-n">{i + 1}</span><s.I size={18} className="hp-step-icon" /><b>{s.t}</b><p>{s.d}</p></li>)}</ol>
    </section>

    <section className="hp-final">
      <div><h2>Pick a company and start.</h2><p>Type a name or ticker. It opens in AI Equity Research with its price, financials and filings ready, no sign-up needed.</p></div>
      <CompanyStart popular={["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "KO", "TSLA"]} />
    </section>

    <footer className="hp-foot">
      <span className="wordmark static"><span className="wm-fin">Fin AI</span><i aria-hidden="true" /><span className="wm-lab">RESEARCH LAB</span></span>
      <p>A research and learning tool, not investment advice. Market data may be delayed; AI answers can be wrong, so check the cited sources.</p>
      <button className="link-btn" onClick={() => launch()}>Open the lab <ArrowRight size={12} /></button>
    </footer>
  </div>;
}
