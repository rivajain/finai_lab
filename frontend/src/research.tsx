// Equity research tabs: Valuation, Financials & health, Dividends, Management & insiders, Forecast, ESG and Documents.
// The company's latest SEC filings (10-K, latest 10-Q, earnings release, proxy statement)
// are fetched automatically for the loaded ticker; ESG and the AI analyst read them.
import React, { useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { DcfMonteCarlo } from "./montecarlo";
import { CountUp, InView, TOOLTIP, activeDot, draw, drawnAt, lastIndexOf, pulseDot } from "./live";
import { notify, setScreenContext } from "./store";
import { CitedMarkdown } from "./cite";
import { UploadUsage, refreshLibrary } from "./library";
import type { Source } from "./chat";
import { IncomeFlow } from "./flow";
import { DividendsTab, FinancialHealth, ManagementTab } from "./company";
import { fmtCount, fmtMoney, fmtPct, fmtPrice, tickMoney } from "./format";

const API = (import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : "")).replace(/\/+$/, "");
const ACCENT = "#f43f5e";
const MUTED = "#8b95a7";
const GRID = "#262626";

export const RESEARCH_TABS: [string, string][] = [
  ["overview", "Overview"], ["valuation", "Valuation"], ["financials", "Financials & health"], ["dividends", "Dividends"],
  ["management", "Management & insiders"], ["forecast", "Forecast"], ["esg", "ESG"], ["documents", "Documents"],
];

type Props = {
  tab: string;
  symbol: string;                 // the loaded ticker, not the one being typed
  model: string;
  growth: number;                 // % revenue growth from the forecast controls
  scenario: string;
  currency?: string;
  forecast: any;
  runForecast: () => void;
  forecasting: boolean;
  uploaded: any;                  // last upload, so the documents list refreshes
};

// ---------------------------------------------------------------- helpers

export async function getJson(url: string, init?: RequestInit) {
  const r = await fetch(API + url, init);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : `Request failed (${r.status})`);
  return d;
}
export const post = (url: string, body: any) =>
  getJson(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

/** Money: compact = K/M/B/T ("$478.83B"); otherwise a price with cents ("$350.37"). */
export function money(v: any, currency = "USD", compact = true) {
  return compact ? fmtMoney(v, currency) : fmtPrice(v, currency);
}
export const pct = (v: any, d = 1, signed = false) => fmtPct(v, d, signed);
export const date = (s?: string | null) => (s ? new Date(s + (s.length === 10 ? "T00:00:00" : "")).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "—");

type Entry = { data?: any; error?: string; promise?: Promise<void> };
/** Results by key, kept for the whole session: switching tabs (which unmounts them) never refetches. */
const CACHE = new Map<string, Entry>();
/** The finished ESG assessment for a ticker, if one was run this session (used by the PDF report). */
export const esgResultFor = (symbol: string) => CACHE.get(`esg:${symbol.toUpperCase()}`)?.data;

/** Load once per key; a tab that remounts while its request is still running waits for that request. */
export function useCached<T>(key: string | null, load: () => Promise<T>, enabled: boolean) {
  const [, bump] = useState(0);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const run = (force = false) => {
    if (!key) return;
    const existing = CACHE.get(key);
    if (existing && !force && !existing.error) { // a failed load is retried, not remembered
      existing.promise?.then(() => alive.current && bump(n => n + 1));
      return;
    }
    const entry: Entry = {};
    entry.promise = load()
      .then(data => { entry.data = data; }, e => { entry.error = e?.message || "Request failed"; })
      .finally(() => { entry.promise = undefined; if (alive.current) bump(n => n + 1); });
    CACHE.set(key, entry);
    bump(n => n + 1);
  };
  useEffect(() => { if (enabled) run(); }, [key, enabled]);
  const entry = key ? CACHE.get(key) : undefined;
  return { data: entry?.data as T | undefined, error: entry?.error, loading: !!entry?.promise, reload: () => run(true) };
}

export function Panel({ title, subtitle, action, children }: { title: string; subtitle?: React.ReactNode; action?: React.ReactNode; children: React.ReactNode }) {
  return <section className="card panel mc-block" data-panel-title={title}>
    <div className="panel-head mc-panel-head"><div><h3>{title}</h3>{subtitle && <span>{subtitle}</span>}</div>{action}</div>
    {children}
  </section>;
}

/** A failed load, with a way to try again (SEC and Yahoo sometimes refuse or time out). */
export function LoadError({ message, retry }: { message: string; retry: () => void }) {
  return <div className="error-box rs-load-error"><span>{message}</span><button className="secondary" onClick={retry}>Try again</button></div>;
}

export function Loading({ text }: { text: string }) {
  return <div className="rs-loading"><span className="loading-spinner" />{text}</div>;
}

// ---------------------------------------------------------------- root

export function ResearchPanel(p: Props) {
  const sym = p.symbol.toUpperCase();
  // Filings load as soon as a ticker loads, whatever the tab, so they are ready for ESG,
  // Documents and the AI analyst.
  const filings = useCached(sym ? `filings:${sym}` : null, () => post("/api/filings/fetch", { symbol: sym }).then((d: any) => {
    const n = d.documents?.length || 0;
    if (n) notify({ title: `${n} SEC filing${n > 1 ? "s" : ""} ready · ${sym}`, detail: d.documents.map((x: any) => x.form).join(", ") + " — searchable by the AI analyst", page: "Equity" });
    else if (d.message) notify({ title: `No SEC filings · ${sym}`, detail: d.message, kind: "info", page: "Equity" });
    return d;
  }, (e: any) => { notify({ title: `SEC filings unavailable · ${sym}`, detail: e.message, kind: "error", page: "Equity" }); throw e; }), !!sym);

  if (!sym || p.tab === "overview") return null;
  if (p.tab === "valuation") return <ValuationTab {...p} symbol={sym} />;
  if (p.tab === "financials") return <FinancialsTab symbol={sym} />;
  if (p.tab === "dividends") return <DividendsTab symbol={sym} />;
  if (p.tab === "management") return <ManagementTab symbol={sym} model={p.model} filingsReady={!filings.loading && !!filings.data} />;
  if (p.tab === "forecast") return <ForecastTab {...p} symbol={sym} />;
  if (p.tab === "esg") return <EsgTab {...p} symbol={sym} filings={filings} />;
  if (p.tab === "documents") return <DocumentsTab symbol={sym} filings={filings} uploaded={p.uploaded} />;
  return null;
}

// ---------------------------------------------------------------- valuation

function ValuationTab(p: Props) {
  const key = `${p.symbol}:${p.growth}:${p.scenario}`;
  const v = useCached(key, () => post("/api/valuation/workstation", {
    symbol: p.symbol, model: p.model || undefined, revenue_growth: p.growth / 100, terminal_growth: 0.025,
    market_return: 0.10, cost_of_debt: 0.045, exit_pe: 20, forecast_years: 5, scenario: p.scenario,
  }).then((d: any) => {
    setScreenContext("Equity", "Valuation tab", JSON.stringify({ symbol: d.symbol, assumptions: d.assumptions, dcf_value_per_share: d.dcf_value_per_share, current_price: d.current_price, upside_to_dcf: d.upside_to_dcf }));
    return d;
  }), true);
  const d: any = v.data;
  const f = d?.market?.fundamentals || {};
  const cur = f.Currency || p.currency || "USD";
  const a = d?.assumptions || {};

  if (v.loading && !d) return <Panel title="Valuation" subtitle="Discounted cash flow from SEC-reported free cash flow"><Loading text="Running the DCF…" /></Panel>;
  if (v.error) return <LoadError message={v.error} retry={v.reload} />;
  if (!d) return null;

  const upside = d.upside_to_dcf;
  // upside = DCF ÷ price − 1, so a negative upside means the price is above the DCF value.
  const verdict = upside == null ? "" : Math.abs(upside) < 0.1 ? "close to" : upside > 0 ? "below" : "above";
  const mcap = f.MarketCapitalization;
  const multiples: [string, any, string][] = [
    ["P/E", f.PERatio == null ? "—" : `${Number(f.PERatio).toFixed(1)}x`, "Price ÷ earnings per share"],
    ["Price / sales", mcap && f.RevenueTTM ? `${(mcap / f.RevenueTTM).toFixed(1)}x` : "—", "Market cap ÷ revenue"],
    ["Price / free cash flow", mcap && f.FCF > 0 ? `${(mcap / f.FCF).toFixed(1)}x` : "—", "Market cap ÷ free cash flow"],
    ["Free-cash-flow yield", mcap && f.FCF ? pct(f.FCF / mcap) : "—", "Free cash flow ÷ market cap"],
    ["EV / free cash flow", mcap && f.FCF > 0 ? `${((mcap + (f.Debt || 0) - (f.Cash || 0)) / f.FCF).toFixed(1)}x` : "—", "(Market cap + debt − cash) ÷ FCF"],
  ];
  const gKeys = d.sensitivity?.length ? Object.keys(d.sensitivity[0]).filter(k => k.startsWith("g_")) : [];

  return <>
    <div className="mc-summary">
      Growing free cash flow at <b>{pct(a.revenue_growth)}</b> a year for {a.forecast_years} years and discounting at a <b>{pct(a.wacc, 2)}</b> WACC,
      the DCF values {p.symbol} at <b>{money(d.dcf_value_per_share, cur, false)}</b> a share. The market price, <b>{money(d.current_price, cur, false)}</b>,
      is {verdict} that{verdict !== "close to" && upside != null ? <> — the DCF is <b>{pct(Math.abs(upside), 0)} {upside > 0 ? "higher" : "lower"}</b></> : null}.
      {upside != null && upside < -0.1 && <> Either the market expects faster growth than {pct(a.revenue_growth, 0)}, or a lower discount rate than this model uses.</>}
    </div>
    <div className="grid four">
      <div className="metric card"><span>DCF value / share</span><b><CountUp value={money(d.dcf_value_per_share, cur, false)} /></b><small>5-year DCF + Gordon terminal value</small></div>
      <div className="metric card"><span>Exit P/E value / share</span><b><CountUp value={money(d.exit_pe_value_per_share, cur, false)} /></b><small>Year-5 earnings × {a.exit_pe}x, discounted</small></div>
      <div className="metric card"><span>Share price</span><b><CountUp value={money(d.current_price, cur, false)} /></b><small>Yahoo Finance</small></div>
      <div className="metric card"><span>DCF vs price</span><b className={upside >= 0 ? "up" : "down"}><CountUp value={fmtPct(upside, 1, true)} /></b><small>{d.numerical_verification?.verified ? "Independent EV check: pass" : "Independent EV check: review"}</small></div>
    </div>
    <div className="grid rs-two">
      <Panel title="From cash flow to value per share" subtitle="Every step of the DCF">
        <div className="forecast-table-wrap"><table className="forecast-table"><tbody>
          <tr><td>Free cash flow (latest year, SEC)</td><td>{money(d.fcf_base, cur)}</td></tr>
          <tr><td>Present value of years 1–{a.forecast_years}</td><td>{money(d.pv_fcfs, cur)}</td></tr>
          <tr><td>Present value of everything after (terminal)</td><td>{money(d.pv_terminal, cur)}</td></tr>
          <tr className="mc-row-typical"><td>Enterprise value</td><td>{money(d.enterprise_value, cur)}</td></tr>
          <tr><td>+ cash − debt</td><td>{money(d.equity_value - d.enterprise_value, cur)}</td></tr>
          <tr className="mc-row-typical"><td>Equity value</td><td>{money(d.equity_value, cur)}</td></tr>
          <tr><td>÷ shares outstanding</td><td>{fmtCount(f.SharesOutstanding)}</td></tr>
          <tr className="mc-row-typical"><td>Value per share</td><td>{money(d.dcf_value_per_share, cur, false)}</td></tr>
        </tbody></table></div>
        <p className="mc-note">The terminal value is {pct(d.pv_terminal / d.enterprise_value, 0)} of enterprise value, so the long-term growth and discount rate matter most.</p>
      </Panel>
      <Panel title="Discount rate (WACC)" subtitle="CAPM cost of equity blended with after-tax cost of debt">
        <div className="forecast-table-wrap"><table className="forecast-table"><tbody>
          <tr><td>Risk-free rate (US 10-year)</td><td>{pct(a.risk_free_rate, 2)}</td></tr>
          <tr><td>Beta vs S&amp;P 500</td><td>{a.beta == null ? "—" : Number(a.beta).toFixed(2)}</td></tr>
          <tr><td>Expected market return</td><td>{pct(a.market_return)}</td></tr>
          <tr className="mc-row-typical"><td>Cost of equity = rf + β × (market − rf)</td><td>{pct(a.cost_of_equity, 2)}</td></tr>
          <tr><td>Cost of debt, after {pct(a.tax_rate, 0)} tax</td><td>{pct(a.cost_of_debt * (1 - a.tax_rate), 2)}</td></tr>
          <tr><td>Debt share of capital</td><td>{pct(a.debt / (a.debt + a.equity_value_market_cap), 2)}</td></tr>
          <tr className="mc-row-typical"><td>WACC</td><td>{pct(a.wacc, 2)}</td></tr>
        </tbody></table></div>
      </Panel>
    </div>
    <div className="grid rs-two">
      <Panel title="Sensitivity" subtitle="Value per share as the discount rate and long-term growth change">
        <div className="forecast-table-wrap"><table className="forecast-table">
          <thead><tr><th className="mc-left">WACC \ growth</th>{gKeys.map(k => <th key={k}>{pct(Number(k.slice(2)))}</th>)}</tr></thead>
          <tbody>{d.sensitivity.map((row: any, i: number) => <tr key={i}>
            <td>{pct(row.wacc, 2)}</td>
            {gKeys.map(k => <td key={k} className={i === 2 && k === "g_0.0250" ? "rs-current" : row[k] >= d.current_price ? "up" : ""}>{money(row[k], cur, false)}</td>)}
          </tr>)}</tbody>
        </table></div>
        <p className="mc-note">Outlined: the central case. Rose: at or above today's price.</p>
      </Panel>
      <Panel title="Market multiples" subtitle="What the share price implies today">
        <div className="forecast-table-wrap"><table className="forecast-table"><tbody>
          {multiples.map(([k, val, how]) => <tr key={k}><td>{k}<div className="rs-sub">{how}</div></td><td>{val}</td></tr>)}
        </tbody></table></div>
      </Panel>
    </div>
    <p className="mc-note rs-hint">Revenue growth ({p.growth}%) and scenario come from the Forecast tab controls; the full assumption set is on the Valuation page.</p>
    <DcfMonteCarlo symbol={p.symbol} model={p.model} growth={p.growth} tg={2.5} marketReturn={10} kd={4.5} pe={20} scenario={p.scenario} page="Equity" />
  </>;
}

// ---------------------------------------------------------------- financials

function Sparkline({ values, ratio }: { values: (number | null)[]; ratio: boolean }) {
  const pts = values.map((v, i) => [i, v] as [number, number | null]).filter(([, v]) => v != null && Number.isFinite(v)) as [number, number][];
  if (pts.length < 2) return <span className="rs-sub">—</span>;
  const w = 76, h = 22, ys = pts.map(([, v]) => v), lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1;
  const x = (i: number) => 3 + (i / (values.length - 1)) * (w - 6), y = (v: number) => h - 3 - ((v - lo) / span) * (h - 6);
  const [li, lv] = pts[pts.length - 1];
  return <svg width={w} height={h} role="img" aria-label={ratio ? "trend" : "trend"} className="rs-spark">
    <polyline points={pts.map(([i, v]) => `${x(i)},${y(v)}`).join(" ")} fill="none" stroke={ACCENT} strokeWidth={1.5} strokeLinejoin="round" />
    <circle cx={x(li)} cy={y(lv)} r={2.5} fill={ACCENT} />
  </svg>;
}

function fmtCell(v: any, unit: string, cur: string) {
  if (v == null) return "—";
  if (unit === "ratio") return pct(v);
  if (unit === "per_share") return money(v, cur, false);
  return money(v, cur);
}

function FinancialsTab({ symbol }: { symbol: string }) {
  const s = useCached(`fin:${symbol}`, () => getJson(`/api/financials/${encodeURIComponent(symbol)}?years=5`).then((d: any) => {
    setScreenContext("Equity", "Financials tab", JSON.stringify({ years: d.fiscal_years.map((y: any) => y.label), rows: d.sections.flatMap((x: any) => x.rows.map((r: any) => [r.label, r.values])) }));
    return d;
  }), true);
  const d: any = s.data;
  if (s.loading && !d) return <Panel title="Financial statements" subtitle="SEC EDGAR XBRL"><Loading text="Reading SEC filings…" /></Panel>;
  if (s.error) return <LoadError message={s.error} retry={s.reload} />;
  if (!d) return null;
  const cur = d.currency || "USD";
  const row = (k: string) => d.sections.flatMap((x: any) => x.rows).find((r: any) => r.key === k)?.values || [];
  const last = (k: string) => { const v = row(k); return v[v.length - 1]; };
  const first = (k: string) => row(k).find((v: any) => v != null);
  const years = d.fiscal_years.map((y: any) => y.label);
  const rev = row("revenue"), n = rev.length;
  const cagr = n > 1 && rev[0] > 0 && rev[n - 1] > 0 ? Math.pow(rev[n - 1] / rev[0], 1 / (n - 1)) - 1 : null;
  const om0 = first("operating_margin"), om1 = last("operating_margin");

  return <>
    <div className="mc-summary">
      {d.name} grew revenue from <b>{money(rev[0], cur)}</b> in {years[0]} to <b>{money(rev[n - 1], cur)}</b> in {years[n - 1]}
      {cagr != null && <> — <b>{pct(cagr)}</b> a year</>}. Operating margin {om0 != null && om1 != null ? <>moved from <b>{pct(om0)}</b> to <b>{pct(om1)}</b></> : "is not fully reported"},
      and the company turned <b>{pct(last("fcf_margin"))}</b> of its latest revenue into free cash flow.
    </div>
    <FinancialHealth health={d.health} currency={cur} />
    <Panel title="Where the money goes" subtitle={`Income statement as a flow · hover any band for the amount · ${cur}`}>
      <IncomeFlow flow={d.income_flow} currency={cur} />
    </Panel>
    {d.sections.map((sec: any) => <Panel key={sec.title} title={sec.title} subtitle={sec.title === "Ratios" ? "Calculated from the reported figures above" : `Fiscal years, as reported in 10-K filings · ${cur}`}>
      <div className="forecast-table-wrap"><table className="forecast-table rs-statement">
        <thead><tr><th className="mc-left">{sec.title === "Ratios" ? "Ratio" : "Line item"}</th>{years.map((y: string) => <th key={y}>{y}</th>)}<th>Trend</th></tr></thead>
        <tbody>{sec.rows.map((r: any) => <tr key={r.key}>
          <td>{r.label}{r.derived && <div className="rs-sub">{r.derived}</div>}</td>
          {r.values.map((v: any, i: number) => <td key={i}>{fmtCell(v, r.unit, cur)}</td>)}
          <td><Sparkline values={r.values} ratio={r.unit === "ratio"} /></td>
        </tr>)}</tbody>
      </table></div>
    </Panel>)}
    <p className="mc-note rs-hint">Source: {d.source}. "—" means the company did not report that line under a standard tag; nothing is estimated.</p>
  </>;
}

// ---------------------------------------------------------------- forecast

function ForecastTab(p: Props) {
  const fin = useCached(`fin:${p.symbol}`, () => getJson(`/api/financials/${encodeURIComponent(p.symbol)}?years=5`), true);
  const asked = useRef("");
  // Run the deterministic scenario model once per ticker so the tab is never empty.
  const forecastFor = p.forecast?.forecast ? String(p.forecast.symbol || "").toUpperCase() : "";
  useEffect(() => {
    if (forecastFor !== p.symbol && !p.forecasting && asked.current !== p.symbol) { asked.current = p.symbol; p.runForecast(); }
  }, [p.symbol, forecastFor]);
  const fc = p.forecast?.forecast && p.forecast.symbol?.toUpperCase() === p.symbol ? p.forecast : null;
  const d: any = fin.data;
  const data = useMemo(() => {
    if (!fc) return [];
    const revenue = d?.sections?.[0]?.rows?.find((r: any) => r.key === "revenue")?.values || [];
    const income = d?.sections?.[0]?.rows?.find((r: any) => r.key === "net_income")?.values || [];
    const hist = (d?.fiscal_years || []).map((y: any, i: number) => ({ label: y.label, revenue: revenue[i], net_income: income[i] }));
    const lastYear = d?.fiscal_years?.length ? Number(d.fiscal_years[d.fiscal_years.length - 1].end.slice(0, 4)) : null;
    if (hist.length) { const h = hist[hist.length - 1]; h.f_revenue = h.revenue; h.f_net_income = h.net_income; }
    const rows = fc.forecast.map((r: any) => ({ label: lastYear ? `FY${lastYear + r.year}E` : `Year ${r.year}`, f_revenue: r.revenue, f_net_income: r.net_income }));
    return [...hist, ...rows];
  }, [fc, d]);
  const cur = d?.currency || p.currency || "USD";
  const split = data.findIndex((r: any) => r.label.endsWith("E")) - 1;

  return <Panel title="Reported history and the scenario path" subtitle={<>Solid: SEC-reported · dashed: the <b>{p.scenario}</b> scenario at {p.growth}% revenue growth (change it in the outlook card below)</>}>
    {!fc ? <Loading text="Building the five-year scenario…" /> : <>
      <div className="mc-legend">
        <span><i className="mc-swatch-line" style={{ background: ACCENT }} />Revenue</span>
        <span><i className="mc-swatch-line" style={{ background: "#e5e7eb" }} />Net income</span>
        <span><i className="mc-swatch-line" style={{ background: MUTED }} />Dashed = scenario estimate</span>
      </div>
      <div className="mc-chart"><InView><ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 8 }}>
          <CartesianGrid stroke={GRID} strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey="label" stroke="#777" tick={{ fontSize: 10 }} />
          <YAxis stroke="#777" tick={{ fontSize: 10 }} width={64} tickFormatter={tickMoney(cur)} />
          <Tooltip {...TOOLTIP} formatter={(v: any, name: any) => [money(v, cur), name]} itemSorter={(i: any) => (String(i.dataKey).startsWith("f_") ? 1 : 0)} />
          {split >= 0 && <ReferenceLine x={data[split]?.label} stroke={MUTED} strokeDasharray="4 4" strokeWidth={1.5} label={{ value: "Latest 10-K", position: "insideTopLeft", fill: MUTED, fontSize: 10 }} />}
          {/* History draws first, then the scenario continues from the latest 10-K. */}
          <Line dataKey="revenue" name="Revenue (reported)" stroke={ACCENT} strokeWidth={2} dot={{ r: 3 }} activeDot={activeDot()} connectNulls {...draw(0)} />
          <Line dataKey="net_income" name="Net income (reported)" stroke="#e5e7eb" strokeWidth={2} dot={{ r: 3 }} activeDot={activeDot("#e5e7eb")} connectNulls {...draw(1)} />
          <Line dataKey="f_revenue" name="Revenue (scenario)" stroke={ACCENT} strokeWidth={2} strokeDasharray="6 4" dot={pulseDot(lastIndexOf(data, "f_revenue"), ACCENT, drawnAt(2, 400))} activeDot={activeDot()} {...draw(2, 400)} />
          <Line dataKey="f_net_income" name="Net income (scenario)" stroke="#e5e7eb" strokeWidth={2} strokeDasharray="6 4" dot={pulseDot(lastIndexOf(data, "f_net_income"), "#e5e7eb", drawnAt(3, 400))} activeDot={activeDot("#e5e7eb")} {...draw(3, 400)} />
        </LineChart>
      </ResponsiveContainer></InView></div>
      <p className="mc-note">The scenario starts from trailing-twelve-month figures, so year one may not line up exactly with the last fiscal year.</p>
    </>}
  </Panel>;
}

// ---------------------------------------------------------------- ESG

const PILLAR_ORDER = ["Environmental", "Social", "Governance"];

function EsgTab(p: Props & { filings: ReturnType<typeof useCached<any>> }) {
  const docs = p.filings.data?.documents || [];
  const ready = !p.filings.loading && !!p.filings.data;
  const esg = useCached(`esg:${p.symbol}`, () => post("/api/esg/analysis", { symbol: p.symbol, model: p.model || undefined }).then((d: any) => {
    notify({ title: `ESG assessment ready · ${p.symbol}`, detail: `${d.sources?.length || 0} cited passages from ${d.documents?.length || 0} filings`, page: "Equity" });
    setScreenContext("Equity", "ESG assessment", d.analysis.slice(0, 1500));
    return d;
  }, (e: any) => { notify({ title: `ESG assessment failed · ${p.symbol}`, detail: e.message, kind: "error", page: "Equity" }); throw e; }), ready && !!p.model);
  const d: any = esg.data;
  const [pdfBusy, setPdfBusy] = useState(false);
  async function downloadEsgPdf(symbol: string, data: any) {
    setPdfBusy(true);
    try {
      await savePdf("/api/reports/equity", { symbol, kind: "esg", esg: data }, `FinAI_${symbol}_ESG_Assessment.pdf`);
      notify({ title: `ESG report downloaded · ${symbol}`, detail: `FinAI_${symbol}_ESG_Assessment.pdf`, page: "Equity" });
    } catch (e: any) { notify({ title: "ESG report failed", detail: e.message, kind: "error", page: "Equity" }); }
    finally { setPdfBusy(false); }
  }

  return <>
    <Panel title="Evidence" subtitle="ESG assessment is written only from these documents">
      {p.filings.loading ? <Loading text="Fetching the latest filings from SEC EDGAR…" /> :
        <div className="rs-doc-chips">{docs.length ? docs.map((x: any) => <a key={x.document_id} className="rs-chip" href={x.url} target="_blank" rel="noreferrer"><b>{x.form}</b>{date(x.filing_date)}</a>) : <span className="mc-sub">{p.filings.data?.message || p.filings.error || "No filings"}</span>}</div>}
      <p className="mc-note">10-K: risk factors, human capital, climate and regulatory disclosures. Proxy (DEF 14A): board independence, executive pay, shareholder proposals. Upload a sustainability report for emissions data — SEC filings rarely include it.</p>
    </Panel>
    <Panel title="ESG assessment" subtitle={d ? `Written by ${d.served_by || d.model} · ${new Date(d.generated_at).toLocaleString()}` : "Grounded in the filings above, with citations"}
      action={<div className="rs-actions">
        {d && <button className="secondary" onClick={() => downloadEsgPdf(p.symbol, d)} disabled={pdfBusy}>{pdfBusy ? "Preparing PDF…" : "Download PDF"}</button>}
        <button className="secondary" onClick={esg.reload} disabled={!ready || esg.loading || !p.model}>{esg.loading ? "Analysing…" : d ? "Regenerate" : "Analyse"}</button>
      </div>}>
      {!p.model ? <div className="mc-sub">The AI model is not configured, so the assessment cannot run. Check the backend OpenRouter settings.</div>
        : esg.loading ? <Loading text="Reading the filings and writing the assessment (up to a minute)…" />
        : esg.error ? <div className="error-box">{esg.error}</div>
        : d ? <><UploadUsage sources={d.sources} inScope={d.uploads_in_scope} /><EsgReport analysis={d.analysis} sources={d.sources} /></>
        : <Loading text="Waiting for the filings…" />}
    </Panel>
    {d?.sources?.length > 0 && <Panel title="Sources cited" subtitle="Passages the assessment was given, grouped by pillar">
      {PILLAR_ORDER.map(pillar => {
        const rows = d.sources.filter((s: any) => s.pillar === pillar);
        return rows.length ? <details key={pillar} className="mc-details rs-sources"><summary>{pillar} · {rows.length} passages</summary>
          {rows.map((s: any) => <div key={s.number} className="rs-source">
            <span className="cite-n">{s.number}</span>
            <div><b>{s.title || s.filename}</b><small>{[s.filing_date && `filed ${date(s.filing_date)}`, s.where].filter(Boolean).join(" · ")}</small>
              <p>{s.excerpt}</p>
              {(s.link || s.url) && <a href={s.link || s.url} target="_blank" rel="noreferrer">Open passage in the filing ↗</a>}</div>
          </div>)}
        </details> : null;
      })}
      <p className="mc-note">{d.disclaimer}</p>
    </Panel>}
  </>;
}

/** POST a report request and save the returned PDF. */
export async function savePdf(path: string, body: any, filename: string) {
  const r = await fetch(API + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(typeof e.detail === "string" ? e.detail : "Report generation failed"); }
  refreshLibrary();  // the backend kept a copy; show it on the Reports page
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a"); a.href = url; a.download = filename; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const PILLAR_ICON: Record<string, string> = { Environmental: "E", Social: "S", Governance: "G" };

/** The ESG write-up laid out as a summary, one card per pillar, then what to monitor and the evidence gaps. */
function EsgReport({ analysis, sources }: { analysis: string; sources?: Source[] }) {
  const sections: { title: string; body: string }[] = [];
  let lead = "";
  for (const part of analysis.split(/^##\s+/m)) {
    const nl = part.indexOf("\n");
    if (!sections.length && !/^\s*[A-Z]/.test(part.slice(0, nl))) { lead += part; continue; }
    if (nl < 0) { if (part.trim()) sections.push({ title: part.trim(), body: "" }); continue; }
    sections.push({ title: part.slice(0, nl).replace(/[#*]/g, "").trim(), body: part.slice(nl + 1).trim() });
  }
  if (!sections.length) return <CitedMarkdown text={analysis} sources={sources} />;
  const find = (re: RegExp) => sections.filter(x => re.test(x.title));
  const summary = find(/summary|overview/i)[0];
  const pillars = PILLAR_ORDER.map(p => sections.find(x => x.title.toLowerCase().startsWith(p.toLowerCase()))).filter(Boolean) as typeof sections;
  const tail = sections.filter(x => x !== summary && !pillars.includes(x));
  // Within a pillar, bold lines like **Disclosures** become small headings.
  const sub = (body: string) => body.replace(/^\*\*([^*]+)\*\*:?\s*$/gm, "#### $1");
  return <div className="esg-report">
    {lead.trim() && <CitedMarkdown text={lead} sources={sources} />}
    {summary && <div className="esg-summary"><span className="esg-kicker">Summary</span><CitedMarkdown text={summary.body} sources={sources} /></div>}
    {pillars.length > 0 && <div className="esg-pillars">{pillars.map(x => <section key={x.title} className={`esg-pillar esg-${x.title[0].toLowerCase()}`}>
      <header><span className="esg-badge">{PILLAR_ICON[PILLAR_ORDER.find(p => x.title.startsWith(p)) || ""] || x.title[0]}</span><h4>{x.title}</h4></header>
      <CitedMarkdown text={sub(x.body)} sources={sources} />
    </section>)}</div>}
    {tail.length > 0 && <div className="esg-tail">{tail.map(x => <section key={x.title} className="esg-note">
      <h4>{x.title}</h4><CitedMarkdown text={sub(x.body)} sources={sources} />
    </section>)}</div>}
  </div>;
}

// ---------------------------------------------------------------- documents

function DocumentsTab({ symbol, filings, uploaded }: { symbol: string; filings: ReturnType<typeof useCached<any>>; uploaded: any }) {
  const [list, setList] = useState<any>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const load = () => getJson(`/api/documents?symbol=${encodeURIComponent(symbol)}`).then(setList).catch(e => setError(e.message));
  useEffect(() => { if (!filings.loading) load(); }, [symbol, filings.loading, filings.data, uploaded?.document_id]);
  async function refresh() {
    setRefreshing(true); setError("");
    try { await post("/api/filings/fetch", { symbol, refresh: true }); await load(); } catch (e: any) { setError(e.message); } finally { setRefreshing(false); }
  }
  const docs = list?.documents || [];
  const info = list?.filings || filings.data;

  return <Panel title={`${symbol} documents`} subtitle={info?.fetched_at ? <>Fetched automatically from SEC EDGAR · {new Date(info.fetched_at).toLocaleString()}{info.cik ? ` · CIK ${info.cik}` : ""}</> : "Latest annual report, quarterly report, earnings release and proxy statement"}
    action={<button className="secondary" onClick={refresh} disabled={refreshing || filings.loading}>{refreshing ? "Checking SEC…" : "Check for new filings"}</button>}>
    {filings.loading && !docs.length ? <Loading text="Fetching the latest filings from SEC EDGAR…" /> : <>
      {(error || filings.error) && <div className="error-box">{error || filings.error}</div>}
      {info?.message && <div className="mc-warning">{info.message}</div>}
      {info?.errors?.length > 0 && <div className="mc-warning">Could not download: {info.errors.join("; ")}</div>}
      {docs.length > 0 && <div className="forecast-table-wrap"><table className="forecast-table">
        <thead><tr><th className="mc-left">Document</th><th className="mc-left">Source</th><th>Filed</th><th>Period</th><th>Indexed</th><th /></tr></thead>
        <tbody>{docs.map((x: any) => <tr key={x.document_id}>
          <td>{x.description || x.filename}<div className="rs-sub">{x.source === "Upload" ? x.filename : x.form}</div></td>
          <td className="mc-meaning">{x.source === "Upload" ? (x.symbol ? `Your upload · ${x.symbol}` : "Your upload · all companies") : x.source}</td>
          <td>{date(x.filing_date)}</td>
          <td>{date(x.report_date)}</td>
          <td>{x.chunks} passages<div className="rs-sub">{Math.round(x.characters / 1000)}k characters{x.truncated ? " · truncated" : ""}</div></td>
          <td>{x.url ? <a href={x.url} target="_blank" rel="noreferrer">Open on SEC ↗</a> : ""}</td>
        </tr>)}</tbody>
      </table></div>}
      <p className="mc-note">The AI analyst and the ESG tab search these documents together and use the passages that best match each question. Files you upload on this page are tagged {symbol}; manage them, or make one apply to every company, under Reports. Uploads are saved and survive a restart; SEC filings are fetched again when needed.</p>
    </>}
  </Panel>;
}
