// Equity research: Financial health (inside Financials), Dividends, and Management & insiders.
// All figures come from SEC filings and Yahoo dividend history via the backend; the only AI part is the
// optional management assessment, which is written from the proxy statement with citations.
import React, { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Check, Minus, X } from "lucide-react";
import { InView, TOOLTIP, activeDot, draw } from "./live";
import { notify, setScreenContext } from "./store";
import { CitedMarkdown } from "./cite";
import { UploadUsage } from "./library";
import { Loading, Panel, date, getJson, money, pct, post, useCached, LoadError } from "./research";
import { fmtCount, tickMoney } from "./format";

const C = { pos: "#34d399", neg: "#e11d48", neutral: "#d4d4d8", muted: "#71717a", accent: "#f43f5e", soft: "#fda4af", grid: "#232328" };
const axis = { stroke: "#52525b", tick: { fontSize: 10.5, fill: "#a1a1aa" }, tickLine: false, axisLine: false };
const compact = (v: any) => fmtCount(v, { decimals: 1 });
const money0 = (v: any, cur: string) => money(v, cur);


type Check = { key?: string; label: string; ok: boolean | null; detail: string };

/** Pass / fail / not-applicable checklist with a one-line tally. */
function Checklist({ checks, noun = "checks" }: { checks: Check[]; noun?: string }) {
  const scored = checks.filter(c => c.ok !== null);
  const passed = scored.filter(c => c.ok).length;
  return <div className="co-checks">
    <div className="co-tally"><b>{passed}</b><span>of {scored.length} {noun} passed{checks.length > scored.length ? ` · ${checks.length - scored.length} not applicable` : ""}</span>
      <i className="co-tally-bar"><em style={{ width: scored.length ? `${(passed / scored.length) * 100}%` : 0 }} /></i></div>
    <ul>{checks.map(c => <li key={c.label} className={c.ok === null ? "na" : c.ok ? "ok" : "bad"}>
      <span className="co-check-icon">{c.ok === null ? <Minus size={13} /> : c.ok ? <Check size={13} /> : <X size={13} />}</span>
      <div><b>{c.label}</b><small>{c.detail}</small></div>
    </li>)}</ul>
  </div>;
}

function Tile({ label, value, sub, tone }: { label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: "pos" | "neg" }) {
  return <div className="co-tile"><span>{label}</span><b className={tone || ""}>{value}</b>{sub && <small>{sub}</small>}</div>;
}

// ---------------------------------------------------------------- financial health

export function FinancialHealth({ health, currency: cur }: { health: any; currency: string }) {
  if (!health?.years?.length) return null;
  const y = health.latest;
  const bars = [
    { name: "Short term", assets: y.current_assets, liabilities: y.current_liabilities },
    { name: "Long term", assets: y.long_term_assets, liabilities: y.long_term_liabilities },
  ].filter(b => b.assets != null && b.liabilities != null);
  const history = health.years.map((x: any) => ({ label: x.label, Debt: x.debt, "Cash & investments": x.cash, "Shareholders' equity": x.equity }));
  const netCash = y.net_debt != null && y.net_debt < 0;
  return <Panel title="Financial health" subtitle={`Balance sheet at the end of ${y.label} · SEC 10-K figures · ${cur}`}>
    <div className="co-health">
      <Checklist checks={health.checks} />
      <div className="co-tiles">
        <Tile label={netCash ? "Net cash" : "Net debt"} value={money0(Math.abs(y.net_debt ?? NaN), cur)} tone={netCash ? "pos" : undefined} sub={netCash ? "More cash than debt" : "Debt minus cash"} />
        <Tile label="Current ratio" value={y.current_ratio != null ? `${y.current_ratio.toFixed(2)}x` : "—"} sub="Short-term assets ÷ bills due within a year" />
        <Tile label="Debt to equity" value={pct(y.debt_to_equity, 0)} sub="Borrowing vs shareholders' money" />
        <Tile label="Net debt / EBITDA" value={y.net_debt_to_ebitda != null ? `${y.net_debt_to_ebitda.toFixed(1)}x` : "—"} sub="Years of operating profit to repay" />
        <Tile label="Interest cover" value={y.interest_cover != null ? `${y.interest_cover.toFixed(1)}x` : "—"} sub="Operating income ÷ interest" />
        <Tile label="Cash runway" value={y.fcf == null ? "—" : y.fcf >= 0 ? "Self-funding" : `${(y.runway_years ?? 0).toFixed(1)} yrs`} tone={y.fcf != null && y.fcf >= 0 ? "pos" : y.fcf != null ? "neg" : undefined} sub={y.fcf != null && y.fcf >= 0 ? "Free cash flow is positive" : "Cash ÷ yearly cash burn"} />
      </div>
    </div>
    {health.note && <p className="co-note">{health.note}</p>}
    <div className="co-charts">
      {bars.length > 0 && <div className="co-chart">
        <h4>Can it cover what it owes?</h4><p>Assets vs liabilities, split by when they fall due</p>
        <div className="co-plot"><InView><ResponsiveContainer width="100%" height="100%">
          <BarChart data={bars} margin={{ top: 6, right: 8, bottom: 0, left: 4 }} barGap={4}>
            <CartesianGrid stroke={C.grid} vertical={false} />
            <XAxis dataKey="name" {...axis} /><YAxis {...axis} width={58} tickFormatter={tickMoney(cur)} />
            <Tooltip {...TOOLTIP} formatter={(v: any, n: any) => [money0(v, cur), n]} cursor={{ fill: "#ffffff08" }} />
            <Legend iconType="square" iconSize={9} wrapperStyle={{ fontSize: 12 }} />
            <Bar dataKey="assets" name="Assets" fill={C.pos} radius={[4, 4, 0, 0]} maxBarSize={56} />
            <Bar dataKey="liabilities" name="Liabilities" fill={C.neg} radius={[4, 4, 0, 0]} maxBarSize={56} />
          </BarChart></ResponsiveContainer></InView></div>
      </div>}
      <div className="co-chart">
        <h4>Debt, cash and equity over time</h4><p>Fiscal year ends; debt includes the part due within a year</p>
        <div className="co-plot"><InView><ResponsiveContainer width="100%" height="100%">
          <LineChart data={history} margin={{ top: 6, right: 12, bottom: 0, left: 4 }}>
            <CartesianGrid stroke={C.grid} vertical={false} />
            <XAxis dataKey="label" {...axis} /><YAxis {...axis} width={58} tickFormatter={tickMoney(cur)} />
            <Tooltip {...TOOLTIP} formatter={(v: any, n: any) => [money0(v, cur), n]} />
            <Legend iconType="plainline" wrapperStyle={{ fontSize: 12 }} />
            <Line dataKey="Debt" stroke={C.neg} strokeWidth={2} dot={{ r: 3 }} activeDot={activeDot(C.neg)} connectNulls {...draw(0)} />
            <Line dataKey="Cash & investments" stroke={C.pos} strokeWidth={2} dot={{ r: 3 }} activeDot={activeDot(C.pos)} connectNulls {...draw(1)} />
            <Line dataKey="Shareholders' equity" stroke={C.neutral} strokeWidth={2} strokeDasharray="5 4" dot={{ r: 3 }} activeDot={activeDot(C.neutral)} connectNulls {...draw(2)} />
          </LineChart></ResponsiveContainer></InView></div>
      </div>
    </div>
  </Panel>;
}

// ---------------------------------------------------------------- dividends

export function DividendsTab({ symbol, name }: { symbol: string; name?: string }) {
  const s = useCached(`div:${symbol}`, () => getJson(`/api/dividends/${encodeURIComponent(symbol)}`).then((d: any) => {
    setScreenContext("Equity", "Dividends tab", JSON.stringify({ yield: d.yield, forward_yield: d.forward_yield, payout_ratio: d.payout_ratio, growth: d.growth, streak: d.streak_years, history: d.history, checks: d.checks?.map((c: any) => [c.label, c.ok, c.detail]) }));
    return d;
  }), true);
  const d: any = s.data;
  if (s.loading && !d) return <Panel title="Dividends" subtitle="Yahoo Finance history · SEC coverage"><Loading text="Reading dividend history…" /></Panel>;
  if (s.error) return <LoadError message={s.error} retry={s.reload} />;
  if (!d) return null;
  const cur = d.currency || "USD";
  const who = name || symbol;
  const dps = (v: any) => v == null ? "—" : money(v, cur, false);
  const sector = d.benchmarks?.sector;

  if (!d.pays_dividend) return <>
    <Panel title="Dividends" subtitle={d.source}>
      <div className="co-nodiv">
        <b>{who} does not pay a dividend{d.last_ever ? ` (last payment ${date(d.last_ever)})` : ""}.</b>
        <p>Companies that do not pay a dividend usually reinvest their cash in growth or return it through share buybacks instead.
          {d.shareholder_yield ? <> In its latest fiscal year, buybacks returned <b>{pct(d.shareholder_yield, 2)}</b> of the company's market value to shareholders.</> : null}
          {" "}For comparison, the S&P 500 yields <b>{pct(d.benchmarks?.market?.yield, 2)}</b>{sector?.yield ? <> and the {sector.name} sector fund ({sector.ticker}) <b>{pct(sector.yield, 2)}</b></> : null}.</p>
      </div>
    </Panel>
  </>;

  const g5 = d.growth?.["5y"];
  const bars = [...d.history.map((h: any) => ({ year: String(h.year), dps: h.dps, kind: "paid" })),
    ...d.projection.filter((p: any) => !d.history.some((h: any) => h.year === p.year)).map((p: any, i: number) => ({ year: `${p.year}${i === 0 ? "" : "e"}`, dps: p.dps, kind: "proj" }))];
  const yields = [
    { name: symbol, value: d.yield, color: C.accent },
    sector?.yield != null && { name: `${sector.name} (${sector.ticker})`, value: sector.yield, color: C.neutral },
    d.benchmarks?.market?.yield != null && { name: "S&P 500 (SPY)", value: d.benchmarks.market.yield, color: C.muted },
  ].filter(Boolean) as any[];
  const coverage = d.coverage.filter((c: any) => c.dividends != null || c.fcf != null).map((c: any) => ({ label: c.label, "Free cash flow": c.fcf, "Dividends paid": c.dividends, Buybacks: c.buybacks }));

  return <>
    <div className="mc-summary">
      {who} pays <b>{dps(d.run_rate_dps)}</b> a share a year ({d.frequency === 4 ? "quarterly" : d.frequency === 12 ? "monthly" : d.frequency === 2 ? "twice a year" : d.frequency === 1 ? "once a year" : `${d.frequency} times a year`}), a <b>{pct(d.forward_yield ?? d.yield, 2)}</b> yield at today's price
      {d.benchmarks?.market?.yield != null && <> versus <b>{pct(d.benchmarks.market.yield, 2)}</b> for the S&P 500</>}.
      {g5 != null && <> It has grown the payout by <b>{pct(g5)}</b> a year over five years</>}
      {d.streak_years > 0 && <> and raised it {d.streak_at_least ? "every year for at least" : "for"} <b>{d.streak_years}</b> straight years</>}.
      {d.payout_ratio != null && <> It pays out <b>{pct(d.payout_ratio, 0)}</b> of its earnings, {d.payout_ratio <= 0.6 ? "leaving plenty of room" : d.payout_ratio <= 0.85 ? "a moderate share" : "a high share that leaves little room for error"}.</>}
    </div>
    <Panel title="Dividend quality" subtitle={`Latest payment ${dps(d.latest?.dps)} on ${date(d.latest?.date)}`}>
      <div className="co-health">
        <Checklist checks={d.checks} />
        <div className="co-tiles">
          <Tile label="Yield (last 12 months)" value={pct(d.yield, 2)} sub={`${dps(d.ttm_dps)} paid per share`} />
          <Tile label="Forward yield" value={pct(d.forward_yield, 2)} sub="Latest payment × payments a year" />
          <Tile label="Payout ratio" value={pct(d.payout_ratio, 0)} sub="Dividends ÷ net income" />
          <Tile label="Cash payout ratio" value={pct(d.cash_payout_ratio, 0)} sub="Dividends ÷ free cash flow" />
          <Tile label="5-year growth" value={g5 == null ? "—" : `${g5 >= 0 ? "+" : ""}${pct(g5)}`} tone={g5 == null ? undefined : g5 >= 0 ? "pos" : "neg"} sub={`10-year ${d.growth?.["10y"] == null ? "—" : pct(d.growth["10y"])} a year`} />
          <Tile label="Total shareholder yield" value={pct(d.shareholder_yield, 2)} sub="Dividends + buybacks ÷ market value" />
        </div>
      </div>
    </Panel>
    <div className="co-charts">
      <Panel title="Dividend per share" subtitle="Calendar-year totals; the lighter bars carry today's rate forward">
        <div className="co-plot tall"><InView><ResponsiveContainer width="100%" height="100%">
          <BarChart data={bars} margin={{ top: 8, right: 8, bottom: 0, left: 4 }}>
            <CartesianGrid stroke={C.grid} vertical={false} />
            <XAxis dataKey="year" {...axis} /><YAxis {...axis} width={48} tickFormatter={(v: any) => money(v, cur, false)} />
            <Tooltip {...TOOLTIP} cursor={{ fill: "#ffffff08" }} formatter={(v: any, _n: any, item: any) => [dps(v), item?.payload?.kind === "proj" ? "Projection (not a forecast)" : "Paid"]} />
            <Bar dataKey="dps" radius={[4, 4, 0, 0]} maxBarSize={34} isAnimationActive>
              {bars.map((b, i) => <Cell key={i} fill={b.kind === "proj" ? "#f43f5e55" : C.accent} stroke={b.kind === "proj" ? C.accent : undefined} strokeDasharray={b.kind === "proj" ? "3 3" : undefined} />)}
            </Bar>
          </BarChart></ResponsiveContainer></InView></div>
        <p className="co-note">Projection: {new Date().getFullYear()} at the current rate, then {g5 != null && g5 > -0.2 && g5 < 0.3 ? `growing ${pct(g5)} a year (the last five years' pace)` : "flat"}. It shows what the past trend implies, not what the board will decide.</p>
      </Panel>
      <Panel title="Yield compared" subtitle={sector ? `Sector matched from SEC industry: ${sector.industry || "—"}` : "Against the S&P 500"}>
        <div className="co-yields">{yields.map(y => <div key={y.name} className="co-yield">
          <span>{y.name}</span>
          <i><em style={{ width: `${Math.min(100, (y.value / Math.max(...yields.map(x => x.value || 0), 0.0001)) * 100)}%`, background: y.color }} /></i>
          <b>{pct(y.value, 2)}</b>
        </div>)}</div>
        <p className="co-note">Fund yields are the last 12 months of distributions ÷ today's price.</p>
      </Panel>
    </div>
    {coverage.length > 0 && <Panel title="Is the dividend paid from real cash?" subtitle={`Fiscal years · SEC 10-K figures · ${cur}`}>
      <div className="co-plot"><InView><ResponsiveContainer width="100%" height="100%">
        <BarChart data={coverage} margin={{ top: 8, right: 8, bottom: 0, left: 4 }} barGap={3}>
          <CartesianGrid stroke={C.grid} vertical={false} />
          <XAxis dataKey="label" {...axis} /><YAxis {...axis} width={58} tickFormatter={tickMoney(cur)} />
          <Tooltip {...TOOLTIP} cursor={{ fill: "#ffffff08" }} formatter={(v: any, n: any) => [money0(v, cur), n]} />
          <Legend iconType="square" iconSize={9} wrapperStyle={{ fontSize: 12 }} />
          <ReferenceLine y={0} stroke="#3f3f46" />
          <Bar dataKey="Free cash flow" fill={C.neutral} radius={[4, 4, 0, 0]} maxBarSize={30} />
          <Bar dataKey="Dividends paid" fill={C.accent} radius={[4, 4, 0, 0]} maxBarSize={30} />
          <Bar dataKey="Buybacks" fill={C.soft} radius={[4, 4, 0, 0]} maxBarSize={30} />
        </BarChart></ResponsiveContainer></InView></div>
      <p className="co-note">When dividends plus buybacks stay below free cash flow, the company is funding them from cash it generates rather than from borrowing or savings. {d.source}.</p>
    </Panel>}
  </>;
}

// ---------------------------------------------------------------- management & insiders

const KIND_CLASS: Record<string, string> = { buy: "pos", sell: "neg", award: "info", exercise: "info", tax: "muted", gift: "muted", other: "muted" };

export function ManagementTab({ symbol, model, filingsReady, name }: { symbol: string; model: string; filingsReady: boolean; name?: string }) {
  const s = useCached(`ins:${symbol}`, () => getJson(`/api/insiders/${encodeURIComponent(symbol)}`).then((d: any) => {
    setScreenContext("Equity", "Management & insiders", JSON.stringify({ roster: d.roster.map((p: any) => [p.name, p.role, p.shares]), summary: d.summary, holders: d.holders.map((h: any) => [h.holder, h.percent]) }));
    return d;
  }), true);
  const [aiOn, setAiOn] = useState(false);
  const ai = useCached(aiOn ? `mgmt:${symbol}` : null, () => post("/api/management/assessment", { symbol, model: model || undefined }).then((d: any) => {
    notify({ title: `Management assessment ready · ${symbol}`, detail: `${d.sources?.length || 0} cited passages from the proxy and 10-K`, page: "Equity" });
    return d;
  }, (e: any) => { notify({ title: `Management assessment failed · ${symbol}`, detail: e.message, kind: "error", page: "Equity" }); throw e; }), aiOn && filingsReady);
  const [all, setAll] = useState(false);
  const [rows, setRows] = useState(25);
  const d: any = s.data;
  const monthly = useMemo(() => (d?.monthly || []).map((m: any) => ({ month: new Date(m.month + "-15").toLocaleDateString(undefined, { month: "short", year: "2-digit" }), Bought: m.bought, Sold: -m.sold })), [d]);
  if (s.loading && !d) return <Panel title="Management & insiders" subtitle="SEC Forms 3, 4, 5 and Schedules 13D/13G"><Loading text="Reading a year of insider filings from SEC EDGAR (about 10 seconds the first time)…" /></Panel>;
  if (s.error) return <LoadError message={s.error} retry={s.reload} />;
  if (!d) return null;
  const sm = d.summary, cur = "USD";
  const trades = (d.trades as any[]).filter(t => all || t.kind === "buy" || t.kind === "sell");
  const officers = d.roster.filter((p: any) => p.officer), directors = d.roster.filter((p: any) => !p.officer);
  const a: any = ai.data;

  const person = (p: any) => <a key={p.cik || p.name} className="co-person" href={p.filing_url} target="_blank" rel="noreferrer" title="Open their latest SEC filing">
    <span className="co-avatar" aria-hidden>{p.name.split(" ").filter(Boolean).slice(0, 1)[0]?.[0]}{p.name.split(" ").filter(Boolean).slice(-1)[0]?.[0]}</span>
    <div><b>{p.name}</b><span>{p.role}</span>
      <small>{p.shares != null ? <>{compact(p.shares)} shares held directly{p.value ? <> · {money(p.value, cur)}</> : null}</> : "No direct holding reported"} · filed {date(p.last_filed)}</small></div>
  </a>;

  return <>
    <div className="mc-summary">
      Over the last 12 months, insiders made <b>{sm.buy_count}</b> open-market purchase{sm.buy_count === 1 ? "" : "s"}{sm.buy_count ? <> worth <b>{money(sm.buy_value, cur)}</b> by {sm.buyers} {sm.buyers === 1 ? "person" : "people"}</> : null}
      {" "}and <b>{sm.sell_count}</b> sale{sm.sell_count === 1 ? "" : "s"}{sm.sell_count ? <> worth <b>{money(sm.sell_value, cur)}</b> by {sm.sellers} {sm.sellers === 1 ? "person" : "people"}</> : null}.
      {sm.planned_sell_share != null && <> <b>{pct(sm.planned_sell_share, 0)}</b> of the sales were pre-scheduled under Rule 10b5-1 trading plans.</>}
      {" "}{sm.buy_count > 0 ? "Purchases are the stronger signal: insiders spend their own money only when they expect the shares to do well." : "Insiders sell for many reasons (taxes, diversification, planned sales), so selling alone is a weak signal; open-market buying would be a strong one."}
    </div>
    <Panel title="Leadership" subtitle={`${officers.length} officers and ${directors.length} directors who filed with the SEC in the last 13 months · click a name for their latest filing`}>
      {officers.length > 0 && <><h4 className="co-h4">Executives</h4><div className="co-people">{officers.map(person)}</div></>}
      {directors.length > 0 && <><h4 className="co-h4">Board and major owners</h4><div className="co-people">{directors.map(person)}</div></>}
      <p className="co-note">Roles and holdings come from each person's latest Form 3, 4 or 5, so they are usually days old. "Held directly" leaves out shares in trusts or family accounts and unvested awards. Biographies, tenure and pay are in the proxy statement; use the AI assessment below.</p>
    </Panel>
    <Panel title="Is the right team steering the ship?" subtitle={a ? `Written by ${a.served_by || a.model} from the proxy statement and 10-K · ${new Date(a.generated_at).toLocaleString()}` : "AI reads the proxy statement (DEF 14A) and the 10-K, citing each claim"}
      action={<button className="secondary" onClick={() => aiOn ? ai.reload() : setAiOn(true)} disabled={ai.loading || (aiOn && !filingsReady)}>{ai.loading ? "Assessing…" : a ? "Regenerate" : "Assess with AI"}</button>}>
      {!aiOn ? <p className="mc-sub">Covers the leadership team's background, board independence and oversight, how executives are paid and what that pay is tied to, and the points to watch. It uses one AI request.</p>
        : !filingsReady ? <Loading text="Waiting for the SEC filings…" />
        : ai.loading ? <Loading text="Reading the proxy statement and writing the assessment (up to a minute)…" />
        : ai.error ? <div className="error-box">{ai.error}</div>
        : a ? <><UploadUsage sources={a.sources} inScope={a.uploads_in_scope} />{!a.has_proxy && <p className="co-note">No proxy statement was found for this company, so board and pay detail may be thin.</p>}<div className="co-ai"><CitedMarkdown text={a.analysis} sources={a.sources} /></div></>
        : null}
    </Panel>
    <Panel title="Insider buying and selling" subtitle="Open-market purchases and sales by month, last 12 months">
      <div className="co-plot"><InView><ResponsiveContainer width="100%" height="100%">
        <BarChart data={monthly} stackOffset="sign" margin={{ top: 8, right: 8, bottom: 0, left: 4 }}>
          <CartesianGrid stroke={C.grid} vertical={false} />
          <XAxis dataKey="month" {...axis} /><YAxis {...axis} width={58} tickFormatter={(v: any) => tickMoney(cur)(Math.abs(v))} />
          <Tooltip {...TOOLTIP} cursor={{ fill: "#ffffff08" }} formatter={(v: any, n: any) => [money(Math.abs(v), cur), n]} />
          <Legend iconType="square" iconSize={9} wrapperStyle={{ fontSize: 12 }} />
          <ReferenceLine y={0} stroke="#52525b" />
          <Bar dataKey="Bought" stackId="t" fill={C.pos} radius={[4, 4, 0, 0]} maxBarSize={28} />
          <Bar dataKey="Sold" stackId="t" fill={C.neg} radius={[0, 0, 4, 4]} maxBarSize={28} />
        </BarChart></ResponsiveContainer></InView></div>
    </Panel>
    <Panel title="Insider transactions" subtitle={`${trades.length} ${all ? "transactions" : "open-market trades"} · from ${sm.filings_read} filings${sm.capped ? " (the most recent; older ones not read)" : ""}`}
      action={<div className="chart-periods" role="group" aria-label="Which transactions"><button type="button" className={!all ? "active" : ""} aria-pressed={!all} onClick={() => setAll(false)}>Buys & sells</button><button type="button" className={all ? "active" : ""} aria-pressed={all} onClick={() => setAll(true)}>All</button></div>}>
      {trades.length === 0 ? <p className="mc-sub">No {all ? "" : "open-market "}transactions in the last 12 months.</p> : <>
        <div className="forecast-table-wrap"><table className="forecast-table co-trades">
          <thead><tr><th className="mc-left">Date</th><th className="mc-left">Insider</th><th className="mc-left">Type</th><th>Shares</th><th>Price</th><th>Value</th><th>Plan</th><th /></tr></thead>
          <tbody>{trades.slice(0, rows).map((t: any, i: number) => <tr key={i}>
            <td className="mc-left">{date(t.date)}</td>
            <td className="mc-left"><b>{t.name}</b><div className="rs-sub">{t.role}</div></td>
            <td className="mc-left"><span className={`co-kind ${KIND_CLASS[t.kind] || "muted"}`}>{t.label}</span></td>
            <td>{compact(t.shares)}</td><td>{t.price ? money(t.price, cur, false) : "—"}</td><td>{t.value ? money(t.value, cur) : "—"}</td>
            <td>{t.kind === "sell" || t.kind === "buy" ? (t.plan_10b5_1 ? <span className="co-plan" title="Pre-scheduled under a Rule 10b5-1 trading plan">10b5-1</span> : "—") : ""}</td>
            <td><a href={t.url} target="_blank" rel="noreferrer" className="co-link">Filing ↗</a></td>
          </tr>)}</tbody>
        </table></div>
        {trades.length > rows && <button className="link-btn co-more" onClick={() => setRows(r => r + 50)}>Show {Math.min(50, trades.length - rows)} more</button>}
      </>}
      <p className="co-note">"Shares withheld for tax" and "Award" are routine pay mechanics, not decisions to buy or sell. A 10b5-1 plan is set up months ahead, so those sales say little about the insider's current view.</p>
    </Panel>
    <Panel title="Major shareholders (5% or more)" subtitle="From Schedules 13D and 13G">
      {d.holders.length ? <div className="forecast-table-wrap"><table className="forecast-table">
        <thead><tr><th className="mc-left">Holder</th><th>Stake</th><th className="mc-left">Type</th><th>As of</th><th /></tr></thead>
        <tbody>{d.holders.map((h: any) => <tr key={h.holder}><td className="mc-left"><b>{h.holder}</b></td><td>{h.percent != null ? `${h.percent.toFixed(2)}%` : "—"}</td>
          <td className="mc-left">{h.type}</td><td>{h.event_date || date(h.filed)}</td><td><a href={h.url} target="_blank" rel="noreferrer" className="co-link">Filing ↗</a></td></tr>)}</tbody>
      </table></div> : <p className="mc-sub">No machine-readable 5% holder filings found for {name || symbol}.</p>}
      <p className="co-note">SEC made these filings machine-readable in December 2024, so only holders who have filed since then are listed; a long-standing holder that has not refiled (or that reports only on Form 13F) will not appear. 13G = passive investor; 13D = may seek to influence the company.</p>
    </Panel>
  </>;
}
