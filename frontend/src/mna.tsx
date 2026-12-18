// M&A Due Diligence: pick an acquirer and a target, set the deal terms, and get the price paid,
// the earnings-per-share impact, breakeven synergies, five-year financial diligence from SEC data,
// and an AI memo on the target's filings with links to the exact passages.
import React, { useEffect, useRef, useState } from "react";
import { CartesianGrid, Line, LineChart, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowRight, Check, CircleAlert, FileText, Upload } from "lucide-react";
import { ACCENT, InView, MUTED, TOOLTIP, activeDot, draw } from "./live";
import { notify, pageCompanies, setPageCompanies, setScreenContext, useStore } from "./store";
import { uploadFiles, UploadUsage } from "./library";
import { NumberField } from "./controls";
import { CitedMarkdown, SourceList } from "./cite";
import { savePdf } from "./research";
import { fmtMoney, fmtPct } from "./format";

const API = (import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : "")).replace(/\/+$/, "");

type Terms = { acquirer: string; target: string; premium: number; stock: number; synergies: string; kd: number; tax: string };
const DEFAULTS: Terms = { acquirer: "", target: "", premium: 30, stock: 50, synergies: "", kd: 6, tax: "" };
const EXAMPLES: [string, string, string][] = [["MSFT", "ADBE", "Big tech buys software"], ["GOOGL", "SNOW", "Loss-making target"], ["PEP", "KDP", "Consumer staples"]];

const money = (v: any, d = 2) => fmtMoney(v, "USD", { decimals: d });
const pct = (v: any, d = 1, sign = false) => fmtPct(v, d, sign);
const mult = (v: any) => v == null ? "—" : `${Number(v).toFixed(1)}x`;

async function post(path: string, body: any) {
  const r = await fetch(API + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(Array.isArray(d.detail) ? d.detail.map((x: any) => `${x.loc?.slice(-1)[0]}: ${x.msg}`).join("; ") : d.detail || "Request failed");
  return d;
}

// ---------------------------------------------------------------- memo layout

type Section = { title: string; body: string };
function splitSections(md: string): Section[] {
  const out: Section[] = [];
  for (const part of md.split(/^#{2,3}\s+/m)) {
    const nl = part.indexOf("\n");
    const title = (nl < 0 ? part : part.slice(0, nl)).replace(/[#*]/g, "").split(/\s[—–]\s/)[0].trim();
    const body = nl < 0 ? "" : part.slice(nl + 1).trim();
    if (title || body) out.push({ title, body });
  }
  return out;
}

type Item = { label: string; text: string };
/** "- **Debt profile:** text" bullets as {label, text}; null when the section is not a list. */
function listItems(body: string): Item[] | null {
  const items: string[] = [];
  let prose = false;
  for (const line of body.split("\n")) {
    const b = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/);
    if (b) items.push(b[1]);
    else if (line.trim() && items.length) items[items.length - 1] += " " + line.trim();
    else if (line.trim()) prose = true;
  }
  if (!items.length || prose) return null;
  return items.map(it => {
    const m = it.match(/^\*\*(.+?)\*\*\s*[:：–—-]?\s*(.*)$/) || it.match(/^([^:]{2,60}):\s+(.*)$/);
    return m ? { label: m[1].replace(/[:：]$/, "").trim(), text: m[2] } : { label: "", text: it };
  });
}

const WORKSTREAMS = [["Financial diligence", "Financial"], ["Commercial diligence", "Commercial"], ["Risk diligence", "Risk"]] as const;

function MnaMemo({ memo, target, acquirer }: { memo: any; target: string; acquirer: string }) {
  const sections = splitSections(memo.memo);
  const get = (re: RegExp) => sections.find(x => re.test(x.title));
  const summary = get(/summary/i), flags = get(/red flag/i), questions = get(/question/i), bottom = get(/bottom line|conclusion/i);
  const streams = WORKSTREAMS.map(([t, short]) => ({ short, s: get(new RegExp(t.split(" ")[0], "i")) })).filter(x => x.s);
  const known = new Set([summary, flags, questions, bottom, ...streams.map(x => x.s)]);
  const other = sections.filter(x => !known.has(x) && x.body);
  const [tab, setTab] = useState(0);
  const [ticked, setTicked] = useState<Set<number>>(new Set());
  const src = memo.sources;
  const text = (t: string) => <CitedMarkdown text={t} sources={src} />;
  if (!summary && !streams.length) return <>{text(memo.memo)}<SourceList text={memo.memo} sources={src} /></>;
  const flagItems = flags ? listItems(flags.body) : null;
  const noFlags = flags && /none identified/i.test(flags.body);
  const qItems = questions ? listItems(questions.body) : null;
  const current = streams[Math.min(tab, streams.length - 1)];
  const items = current?.s ? listItems(current.s.body) : null;
  const byStream = (short: string) => src.filter((x: any) => x.workstream === short).length;

  return <div className="memo">
    <div className="memo-meta">
      <span>Due-diligence memo on <b>{target}</b> for <b>{acquirer}</b></span>
      {memo.served_by && <span>Written by {memo.served_by}</span>}
      <span>{src.length} passages from {memo.documents.length} filings</span>
      <span>{new Date(memo.generated_at).toLocaleString()}</span>
    </div>
    <UploadUsage sources={src} inScope={memo.uploads_in_scope} />
    <div className="rs-doc-chips">{memo.documents.map((d: any) => <a key={d.document_id} className="rs-chip" href={d.url} target="_blank" rel="noreferrer"><b>{d.form}</b>{d.symbol} · {d.filing_date}</a>)}</div>

    {summary && <section className="memo-summary"><span className="esg-kicker">Deal summary</span>{text(summary.body)}</section>}

    <div className="memo-two">
      {flags && <section className={`memo-flags${noFlags ? " clear" : ""}`}>
        <h4><CircleAlert size={15} /> Red flags {flagItems && !noFlags ? <em>{flagItems.length}</em> : null}</h4>
        {flagItems && !noFlags ? <ul>{flagItems.map((f, i) => <li key={i}>{f.label && <b>{f.label}</b>}{text(f.text)}</li>)}</ul> : text(flags.body)}
      </section>}
      {bottom && <section className="memo-bottom"><h4>Bottom line</h4>{text(bottom.body)}</section>}
    </div>

    {streams.length > 0 && <section className="memo-streams">
      <div className="memo-tabs" role="tablist">{streams.map((x, i) => {
        const n = listItems(x.s!.body)?.length;
        return <button key={x.short} role="tab" aria-selected={i === tab} className={i === tab ? "active" : ""} onClick={() => setTab(i)}>
          {x.short}{n ? <em>{n} findings</em> : null}<small>{byStream(x.short)} passages</small></button>;
      })}</div>
      <div className="memo-tab-body">
        {items ? <div className="memo-findings">{items.map((f, i) => <article key={i}>
          {f.label && <h5>{f.label}</h5>}{text(f.text)}
        </article>)}</div> : text(current!.s!.body)}
      </div>
    </section>}

    {questions && <section className="memo-questions">
      <h4>Questions for management <small>Tick them off as you get answers{qItems ? ` · ${ticked.size}/${qItems.length}` : ""}</small></h4>
      {qItems ? <ol>{qItems.map((q, i) => <li key={i} className={ticked.has(i) ? "done" : ""}>
        <label><input type="checkbox" checked={ticked.has(i)} onChange={() => setTicked(t => { const n = new Set(t); n.has(i) ? n.delete(i) : n.add(i); return n; })} />
          <span className="memo-q-n">{i + 1}</span><div>{q.label && <b>{q.label}: </b>}{text(q.text)}</div></label>
      </li>)}</ol> : text(questions.body)}
    </section>}

    {other.map(x => <section key={x.title} className="memo-other"><h4>{x.title}</h4>{text(x.body)}</section>)}

    <SourceList text={memo.memo} sources={src} />
    <p className="mc-note">{memo.disclaimer}</p>
  </div>;
}

/** The grid value closest to x (ties go to the lower value). */
const nearest = (grid: number[], x: number) => grid.reduce((best, g) => Math.abs(g - x) < Math.abs(best - x) - 1e-9 ? g : best, grid[0]);

function Steps({ done, go }: { done: boolean[]; go: (i: number) => void }) {
  const labels = [
    ["Choose the companies", "Who is buying, and who is being bought"],
    ["Set the deal terms", "Premium, cash vs shares, synergies — defaults are fine to start"],
    ["Run the deal analysis", "Price paid, EPS impact, five-year financial diligence"],
    ["Generate the AI memo", "Commercial and risk diligence from the target's SEC filings"],
    ["Download the PDF", "Everything above in one report, with sources"],
  ];
  const next = done.findIndex(d => !d);
  return <ol className="mna-steps">{labels.map(([t, s], i) =>
    <li key={t} className={done[i] ? "done" : i === next ? "next" : ""}>
      <button onClick={() => go(i)}>
        <span className="mna-step-n">{done[i] ? <Check size={13} /> : i + 1}</span>
        <span><b>{t}</b><small>{s}</small></span>
      </button>
    </li>)}</ol>;
}

export function MandALab({ Head, Card }: { Head: any; Card: any }) {
  const [t, setT] = useState<Terms>(DEFAULTS);
  const [an, setAn] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [memo, setMemo] = useState<any>(null);
  const [memoBusy, setMemoBusy] = useState(false);
  const [memoError, setMemoError] = useState("");
  const [pdfBusy, setPdfBusy] = useState(false);
  const [pdfDone, setPdfDone] = useState(false);
  const [uploads, setUploads] = useState<string[]>([]);
  const [uploading, setUploading] = useState(false);
  const [model, setModel] = useState("");
  // The sidebar cards' × clears the deal and everything built on it.
  const has = useStore(s => pageCompanies(s, "M&A").length > 0);
  useEffect(() => { if (!has) { setAn(null); setMemo(null); setMemoError(""); setPdfDone(false); } }, [has]);
  const refs = [useRef<HTMLDivElement>(null), useRef<HTMLDivElement>(null), useRef<HTMLDivElement>(null), useRef<HTMLDivElement>(null), useRef<HTMLDivElement>(null)];
  useEffect(() => { fetch(API + "/api/models").then(r => r.json()).then(d => setModel(d.default_model || "")).catch(() => {}); }, []);

  const picked = !!t.acquirer.trim() && !!t.target.trim();
  const stale = an && (an.acquirer.symbol !== t.acquirer.trim().toUpperCase() || an.target.symbol !== t.target.trim().toUpperCase());
  const done = [picked, picked && !!an, !!an && !stale, !!memo && !stale, pdfDone];
  const go = (i: number) => refs[Math.min(i, 4)].current?.scrollIntoView({ behavior: "smooth", block: "start" });
  const set = (k: keyof Terms, v: any) => setT(p => ({ ...p, [k]: v }));

  async function run(override?: Partial<Terms>) {
    const x = { ...t, ...override };
    if (!x.acquirer.trim() || !x.target.trim()) { setError("Enter both an acquirer and a target ticker (step 1)."); go(0); return; }
    setBusy(true); setError("");
    try {
      const d = await post("/api/mna/analysis", {
        acquirer: x.acquirer, target: x.target, premium: x.premium / 100, stock_pct: x.stock / 100, cost_of_debt: x.kd / 100,
        synergies: String(x.synergies).trim() === "" ? null : Number(x.synergies) * 1e9, tax_rate: String(x.tax).trim() === "" ? null : Number(x.tax) / 100,
      });
      if (memo && (memo.acquirer !== d.acquirer.symbol || memo.target !== d.target.symbol)) setMemo(null);
      setAn(d); setPdfDone(false);
      setPageCompanies("M&A", [{ symbol: d.acquirer.symbol, name: d.acquirer.name, role: "Acquirer" }, { symbol: d.target.symbol, name: d.target.name, role: "Target" }]);
      const acc = d.accretion;
      setScreenContext("M&A", `${d.acquirer.symbol} acquiring ${d.target.symbol}`, JSON.stringify({ deal: d.deal, accretion: acc, assumptions: d.assumptions, warnings: d.warnings, findings: Object.fromEntries(Object.entries(d.diligence).map(([k, v]: any) => [k, v.findings.map((f: any) => f.text)])) }));
      notify({ title: `Deal analysis ready · ${d.acquirer.symbol} / ${d.target.symbol}`, detail: `${pct(acc.accretion, 1, true)} EPS in year one (${acc.verdict})`, page: "M&A" });
      setTimeout(() => go(2), 150);
    } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }

  async function writeMemo() {
    if (!an) return;
    setMemoBusy(true); setMemoError("");
    try {
      const d = await post("/api/mna/diligence", { acquirer: an.acquirer.symbol, target: an.target.symbol, model: model || undefined, analysis: an });
      setMemo({ ...d, acquirer: an.acquirer.symbol, target: an.target.symbol });
      setScreenContext("M&A", `Diligence memo ${an.acquirer.symbol} / ${an.target.symbol}`, d.memo.slice(0, 2500));
      notify({ title: `Diligence memo ready · ${an.target.symbol}`, detail: `${d.sources.length} passages from ${d.documents.length} filings`, page: "M&A" });
    } catch (e: any) {
      setMemoError(e.message);
      notify({ title: "Diligence memo failed", detail: e.message, kind: "error", page: "M&A" });
    } finally { setMemoBusy(false); }
  }

  async function download() {
    if (!an) return;
    setPdfBusy(true);
    const name = `FinAI_${an.acquirer.symbol}_${an.target.symbol}_MA_Diligence.pdf`;
    try {
      await savePdf("/api/reports/equity", { symbol: an.acquirer.symbol, kind: "mna", mna: { analysis: an, memo: memo && memo.target === an.target.symbol ? memo : {} } }, name);
      setPdfDone(true);
      notify({ title: "M&A report downloaded", detail: name, page: "M&A" });
    } catch (e: any) { notify({ title: "M&A report failed", detail: e.message, kind: "error", page: "M&A" }); }
    finally { setPdfBusy(false); }
  }

  async function upload(files: FileList | null) {
    if (!files?.length) return;
    setUploading(true);
    // Tagged with the target: the memo is about the target, and the upload then stays out of other companies' answers.
    const done = await uploadFiles(Array.from(files), an?.target?.symbol || "", "M&A");
    setUploads(u => [...u, ...done.map(d => d.filename)]);
    setUploading(false);
  }

  const acc = an?.accretion, deal = an?.deal, asm = an?.assumptions;
  const A = an?.acquirer, T = an?.target;
  const curve = (an?.synergy_curve || []).map((p: any) => ({ s: +(p.synergies / 1e9).toFixed(3), a: +(p.accretion * 100).toFixed(3) }));
  const field = (k: keyof Terms, label: string, hint: string, props: any = {}) =>
    <label title={hint}>{label}{props.type === "number"
      ? <NumberField value={t[k] as any} onChange={e => set(k, (typeof DEFAULTS[k] === "string" ? e.target.value : Number(e.target.value)) as any)} onKeyDown={e => e.key === "Enter" && run()} {...props} />
      : <input value={t[k] as any} onChange={e => set(k, e.target.value)} onKeyDown={e => e.key === "Enter" && run()} {...props} />}<small>{hint}</small></label>;

  return <>
    <Head eyebrow="RESEARCH / TRANSACTIONS" title="M&A Due Diligence"
      description="Would buying one company raise or lower the buyer's earnings per share, what would it cost, and what do the target's filings say could go wrong?"
      action={an && <button className="secondary" onClick={download} disabled={pdfBusy}>{pdfBusy ? "Building PDF…" : "Download PDF"}</button>} />

    <div className="card panel mna-guide">
      <div className="mna-guide-head"><b>How to use this page</b><span>Five steps, top to bottom. Each one ticks off when it's done; click a step to jump to it.</span></div>
      <Steps done={done} go={go} />
    </div>

    <div ref={refs[0]} className="card panel mc-block mna-inputs">
      <div className="panel-head"><div><h3><span className="mna-badge">1</span>Choose the companies</h3><span>US-listed tickers. Data comes from SEC filings and Yahoo Finance.</span></div></div>
      <div className="mna-pair">
        <label>Acquirer (buyer)<input className="mna-ticker" value={t.acquirer} placeholder="e.g. MSFT" onChange={e => set("acquirer", e.target.value.toUpperCase())} onKeyDown={e => e.key === "Enter" && run()} /></label>
        <ArrowRight className="mna-arrow" size={22} />
        <label>Target (company being bought)<input className="mna-ticker" value={t.target} placeholder="e.g. ADBE" onChange={e => set("target", e.target.value.toUpperCase())} onKeyDown={e => e.key === "Enter" && run()} /></label>
        <div className="mna-examples"><span>Or try a hypothetical example:</span>
          {EXAMPLES.map(([a, b, note]) => <button key={a + b} className="company-preset" disabled={busy} title={note}
            onClick={() => { setT(p => ({ ...p, acquirer: a, target: b })); run({ acquirer: a, target: b }); }}><b>{a}</b> → <b>{b}</b></button>)}
        </div>
      </div>
    </div>

    <div ref={refs[1]} className="card panel mc-block mna-inputs">
      <div className="panel-head"><div><h3><span className="mna-badge">2</span>Set the deal terms</h3><span>Leave the defaults to start — you can change them and re-run at any time.</span></div>
        <button className="primary" onClick={() => run()} disabled={busy || !picked}>{busy ? "Analysing…" : an && !stale ? "Re-run analysis" : "Run deal analysis"}</button></div>
      <div className="valuation-controls mna-terms">
        {field("premium", "Premium %", "How much above today's share price the buyer pays", { type: "number", step: 5, min: 0 })}
        {field("stock", "Paid in shares %", "The rest is paid in cash, borrowed at the cost of debt", { type: "number", step: 25, min: 0, max: 100 })}
        {field("synergies", "Synergies $B a year", "Pre-tax savings or extra profit. Blank = 2% of the target's revenue", { type: "number", step: 0.1, min: 0, placeholder: "auto" })}
        {field("kd", "Cost of new debt %", "Interest rate on the borrowing for the cash part", { type: "number", step: 0.25, min: 0 })}
        {field("tax", "Tax rate %", "Blank = the buyer's effective tax rate", { type: "number", step: 1, min: 0, placeholder: "auto" })}
      </div>
      {error && <div className="error-box">{error}</div>}
    </div>

    <div ref={refs[2]}>
      {!an && !busy && <div className="card panel mna-empty"><FileText size={22} /><p>Results appear here after step 2.</p><span>Pick two companies (or an example above) and press <b>Run deal analysis</b>.</span></div>}
      {busy && !an && <div className="card panel mna-empty"><span className="loading-spinner" /><p>Pulling prices and five years of SEC financials for both companies…</p></div>}
      {an && <>
        {stale && <div className="mc-warning">The tickers above have changed — press <b>Run deal analysis</b> to update these results.</div>}
        <div className={`card panel mna-verdict ${acc.verdict}`}>
          <div className="mna-verdict-num">{pct(acc.accretion, 1, true)}<small>{acc.verdict === "accretive" ? "Accretive" : acc.verdict === "dilutive" ? "Dilutive" : "Neutral"}</small></div>
          <div className="mna-verdict-text">
            <h3>{A.name} buying {T.name}</h3>
            <p>Paying <b>{money(deal.offer_price)}</b> a share ({pct(asm.premium, 0)} above {money(T.price)}), or <b>{money(deal.equity_value)}</b> in total, would move {A.symbol}'s earnings per share
              from <b>{money(acc.standalone_eps)}</b> to <b>{money(acc.pro_forma_eps)}</b> in the first year — {acc.verdict === "accretive" ? "an increase" : acc.verdict === "dilutive" ? "a decrease" : "no real change"}.
              {acc.breakeven_synergies > 0
                ? <> It needs <b>{money(acc.breakeven_synergies)}</b> a year of pre-tax synergies just to break even; you assumed <b>{money(asm.synergies)}</b>{an.synergies_defaulted ? " (2% of the target's revenue)" : ""}.</>
                : <> It adds to EPS even with no synergies.</>}
            </p>
            <small>Before integration costs, fees and purchase-price amortisation. {asm.financing}</small>
          </div>
        </div>
        {an.warnings?.map((w: string) => <div key={w} className="mc-warning"><CircleAlert size={14} /> {w}</div>)}
        <div className="grid four mna-tiles">
          {[["Offer per share", money(deal.offer_price), `${pct(asm.premium, 0)} premium`], ["Equity value", money(deal.equity_value), `EV ${money(deal.enterprise_value)}`],
            ["EV / revenue", mult(deal.ev_to_revenue), "What the buyer pays per $1 of sales"], ["P/E paid", mult(deal.pe_paid), `${A.symbol} trades at ${mult(A.pe)}`],
            ["New shares issued", `${(deal.new_shares / 1e6).toFixed(1)}M`, `${T.symbol} holders would own ${pct(deal.target_ownership)}`], ["New debt", money(deal.cash_consideration), `at ${pct(asm.cost_of_debt, 2)}`],
            ["Breakeven synergies", acc.breakeven_synergies > 0 ? money(acc.breakeven_synergies) : "None needed", "Pre-tax, a year"], ["Net debt / free cash flow", mult(an.pro_forma.net_debt_to_fcf), "Years of cash flow to repay, combined"]]
            .map(([l, v, s]) => <div key={l} className="metric card"><span>{l}</span><b>{v}</b><small>{s}</small></div>)}
        </div>

        <div className="rs-two">
          <Card title="How synergies change the EPS impact" subtitle="Year-one EPS change at each level of annual pre-tax synergies">
            <div className="chart-md"><InView><ResponsiveContainer width="100%" height="100%" key={JSON.stringify(asm)}>
              <LineChart data={curve} margin={{ top: 12, right: 16, bottom: 4, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#222633" />
                <XAxis dataKey="s" type="number" domain={["dataMin", "dataMax"]} stroke="#697386" tick={{ fontSize: 10 }} tickFormatter={(v: any) => `$${Number(v).toFixed(1)}B`} />
                <YAxis stroke="#697386" tick={{ fontSize: 10 }} width={48} tickFormatter={(v: any) => `${Number(v).toFixed(1)}%`} />
                <Tooltip {...TOOLTIP} labelFormatter={(v: any) => `Synergies $${Number(v).toFixed(2)}B a year`} formatter={(v: any) => [`${Number(v) > 0 ? "+" : ""}${Number(v).toFixed(2)}%`, "EPS change"]} />
                <ReferenceLine y={0} stroke={MUTED} strokeDasharray="4 4" label={{ value: "Break-even", position: "insideBottomRight", fill: MUTED, fontSize: 10 }} />
                <Line type="monotone" dataKey="a" name="EPS change" stroke={ACCENT} strokeWidth={2.5} dot={false} activeDot={activeDot()} {...draw(0)} />
                <ReferenceDot x={+(asm.synergies / 1e9).toFixed(3)} y={+(acc.accretion * 100).toFixed(3)} r={6} fill={ACCENT} stroke="#0b0b0b" strokeWidth={2} className="live-pop" label={{ value: "Your deal", position: "top", fill: "#e5e5e5", fontSize: 10 }} />
              </LineChart>
            </ResponsiveContainer></InView></div>
          </Card>
          <Card title="Premium vs how it's paid" subtitle="Year-one EPS change; your terms are outlined">
            <div className="mna-heat">
              <table><thead><tr><th>Premium ↓ / paid in shares →</th>{an.sensitivity.stock_mixes.map((m: number) => <th key={m}>{pct(m, 0)}</th>)}</tr></thead>
                <tbody>{an.sensitivity.rows.map((r: any) => <tr key={r.premium} className={r.premium === nearest(an.sensitivity.rows.map((x: any) => x.premium), asm.premium) ? "mine-row" : ""}><th>{pct(r.premium, 0)}</th>{an.sensitivity.stock_mixes.map((m: number) => {
                  const v = r[`stock_${m.toFixed(2)}`];
                  // outline only the one cell closest to your terms (35% sits between rows; pick one, not both)
                  const mine = r.premium === nearest(an.sensitivity.rows.map((x: any) => x.premium), asm.premium) && m === nearest(an.sensitivity.stock_mixes, asm.stock_pct);
                  const a = Math.min(1, Math.abs(v) / 0.1);
                  return <td key={m} className={mine ? "mine" : ""} style={{ background: v >= 0 ? `rgba(16,185,129,${0.12 + 0.5 * a})` : `rgba(225,29,72,${0.12 + 0.5 * a})` }}>{pct(v, 1, true)}</td>;
                })}</tr>)}</tbody></table>
              <p className="mc-note">Green raises the buyer's EPS, red lowers it. Paying in shares helps when the buyer's shares are expensive relative to the target's earnings; cash helps when borrowing is cheap.</p>
            </div>
          </Card>
        </div>

        <Card title="Where the pro forma EPS comes from" subtitle="Year one, before integration costs">
          <div className="mna-bridge">
            {[[`${A.symbol} net income`, A.net_income], [`+ ${T.symbol} net income`, T.net_income], ["+ Synergies after tax", acc.after_tax_synergies], ["− Interest on new debt after tax", -acc.after_tax_interest]]
              .map(([l, v]: any) => <div key={l}><span>{l}</span><b className={v < 0 ? "neg" : ""}>{money(v)}</b></div>)}
            <div className="total"><span>= Combined net income</span><b>{money(acc.pro_forma_net_income)}</b></div>
            <div><span>÷ Shares ({(A.shares / 1e9).toFixed(3)}B + {(deal.new_shares / 1e9).toFixed(3)}B new)</span><b>{(acc.pro_forma_shares / 1e9).toFixed(3)}B</b></div>
            <div className="total"><span>= Pro forma EPS vs {money(acc.standalone_eps)} standalone</span><b>{money(acc.pro_forma_eps)}</b></div>
          </div>
          <p className="mc-note">Check: at the breakeven synergies the EPS change is exactly zero — {an.numerical_verification.verified ? "passed" : "review"}.</p>
        </Card>

        <div className="rs-two">{[T.symbol, A.symbol].map((sym: string) => {
          const fd = an.diligence[sym];
          const rows = (fd?.rows || []).filter((r: any) => r.revenue);
          return <Card key={sym} title={`${sym === T.symbol ? "Target" : "Acquirer"} financial diligence · ${sym}`} subtitle="Five years of 10-K data, read for you">
            <ul className="mna-findings">{fd?.findings.map((f: any) => <li key={f.text} className={f.level}><i />{f.text}</li>)}</ul>
            {rows.length > 0 && <div className="forecast-table-wrap"><table className="forecast-table">
              <thead><tr><th className="mc-left">Year</th><th>Revenue</th><th>Growth</th><th>Op. margin</th><th>FCF margin</th><th>FCF / NI</th><th>Net debt</th></tr></thead>
              <tbody>{rows.map((r: any) => <tr key={r.year}><td className="mc-left">{r.year}</td><td>{money(r.revenue, 1)}</td><td>{pct(r.growth)}</td><td>{pct(r.operating_margin)}</td><td>{pct(r.fcf_margin)}</td><td>{pct(r.fcf_conversion, 0)}</td><td>{money(r.net_debt, 1)}</td></tr>)}</tbody>
            </table></div>}
          </Card>;
        })}</div>
      </>}
    </div>

    <div ref={refs[3]}>
      <Card title="4 · AI diligence memo" subtitle={an ? `Commercial, risk and financial diligence on ${T.symbol}, written from its SEC filings and your uploads` : "Available after the deal analysis"}
        action={<div className="rs-actions">
          <label className="secondary upload-btn mna-upload"><Upload size={14} /> {uploading ? "Indexing…" : "Add documents"}<input type="file" multiple accept=".pdf,.txt,.md,.csv" hidden onChange={e => { upload(e.target.files); e.target.value = ""; }} /></label>
          <button className="primary" onClick={writeMemo} disabled={!an || stale || memoBusy}>{memoBusy ? "Writing…" : memo && !stale ? "Rewrite memo" : "Generate memo"}</button>
        </div>}>
        {uploads.length > 0 && <div className="rs-doc-chips">{uploads.map(u => <span key={u} className="rs-chip"><b>Upload · {T?.symbol}</b>{u}</span>)}</div>}
        {!an ? <p className="mc-sub">Run the deal analysis first (steps 1–3). Optionally add the target's data-room documents — contracts, management accounts, presentations — and they will be cited too.</p>
          : memoBusy ? <div className="rs-loading"><span className="loading-spinner" />Fetching {T.symbol}'s filings and writing the memo — up to a minute…</div>
          : memoError ? <div className="error-box">{memoError}</div>
          : memo && memo.target === T.symbol ? <MnaMemo memo={memo} target={T.symbol} acquirer={A.symbol} />
          : <p className="mc-sub">Press <b>Generate memo</b>. FinAI reads {T.symbol}'s latest 10-K, earnings release and proxy statement and writes a cited memo: deal summary, financial, commercial and risk diligence, red flags and questions for management.</p>}
      </Card>
    </div>

    <div ref={refs[4]} className="card panel mna-final">
      <div><h3><span className="mna-badge">5</span>Download the report</h3>
        <span>{an ? `A PDF with the deal terms, EPS bridge, sensitivity, five-year diligence${memo && !stale ? ", the AI memo and its sources" : " (generate the memo first to include it)"}.` : "Available after the deal analysis."}</span></div>
      <button className="primary" onClick={download} disabled={!an || stale || pdfBusy}>{pdfBusy ? "Building PDF…" : pdfDone ? "Download again" : "Download PDF"}</button>
    </div>
  </>;
}
