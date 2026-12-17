// "Where the money goes": an income-statement flow (Sankey) chart drawn in plain SVG from the SEC figures
// that /api/financials returns as income_flow. Four fixed columns, so the layout is exact and readable:
//   revenue → gross profit / cost of revenue → operating income (+ other income) / operating expenses → net income, tax, cost lines
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useInView } from "./live";
import { fmtMoney } from "./format";

type Year = any;
type Kind = "rev" | "profit" | "cost" | "income";
type Node = { id: string; label: string; value: number; col: number; kind: Kind; x: number; y: number; h: number; note?: string };
type Link = { s: string; t: string; value: number; kind: Kind; sy: number; ty: number; w: number };

const COLOR: Record<Kind, string> = { rev: "#d4d4d8", profit: "#34d399", income: "#6ee7b7", cost: "#e11d48" };
const NODE_W = 12, TOP = 46, MIN_SLOT = 34, RIGHT_LABELS = 210;

const fmt = (v: number, cur = "USD") => fmtMoney(v, cur, { decimals: 1 });
const pctOf = (v: number, rev: number) => `${((v / rev) * 100).toFixed(1)}%`;

function layout(y: Year, width: number) {
  const rev = y.revenue, k0 = 1;
  const otherCost = y.other_non_operating > 0 ? y.other_non_operating : 0;
  const otherIncome = y.other_non_operating < 0 ? -y.other_non_operating : 0;
  // the tallest column is revenue plus the gap above cost of revenue; scale so revenue is ~330px
  const k = 330 / rev * k0;
  const colX = (c: number) => 8 + c * ((width - RIGHT_LABELS - 8 - NODE_W) / 3);
  const N: Record<string, Node> = {};
  const add = (id: string, label: string, value: number, col: number, kind: Kind, top: number, note?: string) =>
    (N[id] = { id, label, value, col, kind, x: colX(col), y: top, h: Math.max(value * k, 2), note });

  add("revenue", "Revenue", rev, 0, "rev", TOP);
  add("gross", "Gross profit", y.gross_profit, 1, "profit", TOP);
  add("cor", "Cost of revenue", y.cost_of_revenue, 1, "cost", TOP + y.gross_profit * k + 52);
  add("op", "Operating income", y.operating_income, 2, "profit", TOP);
  let c2 = TOP + y.operating_income * k + 52;
  if (otherIncome > 0) { add("oinc", "Other income", otherIncome, 2, "income", c2, "Net interest, investment gains and one-off items, reported below operating income"); c2 += otherIncome * k + 52; }
  add("opex", "Operating expenses", y.operating_expenses, 2, "cost", Math.max(c2, TOP + y.operating_income * k + 52));

  // last column: what profit became, then what the operating expenses were
  let cur = TOP;
  const place = (id: string, label: string, value: number, kind: Kind, note?: string) => {
    const n = add(id, label, value, 3, kind, cur, note);
    cur += Math.max(n.h, MIN_SLOT) + 10;
  };
  place("net", "Net income", y.net_income, "profit");
  if (y.tax > 0) place("tax", "Income tax", y.tax, "cost");
  if (otherCost > 0) place("ocost", "Other costs", otherCost, "cost", "Net interest, investment losses and one-off charges, reported below operating income");
  cur = Math.max(cur + 18, N.opex.y - 10);
  for (const p of y.opex_parts) place(p.key, p.label, p.value, "cost");

  const L: Link[] = [];
  const out: Record<string, number> = {}, inn: Record<string, number> = {};
  const link = (s: string, t: string, value: number, kind: Kind) => {
    if (!(value > 0) || !N[s] || !N[t]) return;
    const w = value * k;
    const sy = N[s].y + (out[s] || 0), ty = N[t].y + (inn[t] || 0);
    out[s] = (out[s] || 0) + w; inn[t] = (inn[t] || 0) + w;
    L.push({ s, t, value, kind, sy, ty, w });
  };
  link("revenue", "gross", y.gross_profit, "profit");
  link("revenue", "cor", y.cost_of_revenue, "cost");
  link("gross", "op", y.operating_income, "profit");
  link("gross", "opex", y.operating_expenses, "cost");
  link("op", "net", y.net_income - otherIncome, "profit");
  link("oinc", "net", otherIncome, "income");
  link("op", "tax", y.tax, "cost");
  link("op", "ocost", otherCost, "cost");
  for (const p of y.opex_parts) link("opex", p.key, p.value, "cost");
  const height = Math.max(...Object.values(N).map(n => n.y + Math.max(n.h, n.col === 3 ? MIN_SLOT - 8 : 0))) + 16;
  return { nodes: Object.values(N), links: L, height, k };
}

const ribbon = (l: Link, N: Record<string, Node>) => {
  const x0 = N[l.s].x + NODE_W, x1 = N[l.t].x, xm = (x0 + x1) / 2;
  return `M${x0},${l.sy} C${xm},${l.sy} ${xm},${l.ty} ${x1},${l.ty} L${x1},${l.ty + l.w} C${xm},${l.ty + l.w} ${xm},${l.sy + l.w} ${x0},${l.sy + l.w} Z`;
};

export function IncomeFlow({ flow, currency = "USD" }: { flow: Year[]; currency?: string }) {
  const usable = (flow || []).filter(y => y.usable);
  const [pick, setPick] = useState<string | null>(null);
  const year = usable.find(y => y.label === pick) || usable[usable.length - 1];
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(900);
  const [seenRef, seen] = useInView<HTMLDivElement>(0.2);
  const [hover, setHover] = useState<{ id: string; x: number; y: number; html: React.ReactNode } | null>(null);

  useLayoutEffect(() => {
    const el = box.current; if (!el) return;
    const ro = new ResizeObserver(() => setWidth(Math.max(720, el.clientWidth)));
    ro.observe(el); setWidth(Math.max(720, el.clientWidth));
    return () => ro.disconnect();
  }, []);
  useEffect(() => setHover(null), [year?.label]);

  const g = useMemo(() => year ? layout(year, width) : null, [year, width]);
  if (!usable.length) {
    const why = (flow || []).at(-1)?.reason;
    return <div className="empty-state flow-empty">{why || "No income statement breakdown is available for this company."}</div>;
  }
  if (!g) return null;
  const N = Object.fromEntries(g.nodes.map(n => [n.id, n]));
  const rev = year.revenue;
  const lit = (id: string) => !hover || hover.id === id || hover.id.split(">").includes(id);
  const linkLit = (l: Link) => !hover || hover.id === `${l.s}>${l.t}` || hover.id === l.s || hover.id === l.t;
  const tip = (e: React.MouseEvent, id: string, html: React.ReactNode) => {
    const r = box.current!.getBoundingClientRect();
    setHover({ id, x: e.clientX - r.left + box.current!.scrollLeft, y: e.clientY - r.top, html });
  };
  const per100 = (v: number) => `$${((v / rev) * 100).toFixed(0)}`;
  const visible = (v: number) => Math.abs(v / rev) * 100 >= 0.5; // would print at least "$1"
  const parts = year.opex_parts as any[];

  return <div className="flow">
    <div className="flow-top">
      <p className="flow-lead">
        Of every <b>$100</b> of revenue in {year.label}, <b>{per100(year.cost_of_revenue)}</b> paid for the products and services sold,{" "}
        <b>{per100(year.operating_expenses)}</b> ran the business{parts.find(p => p.key === "rd") ? <> (including <b>{per100(parts.find(p => p.key === "rd").value)}</b> on R&amp;D)</> : null},{" "}
        <b>{per100(year.tax)}</b> went in tax{year.other_non_operating > 0 && visible(year.other_non_operating) ? <>, <b>{per100(year.other_non_operating)}</b> went on interest and other costs</> : null}{" "}
        and <b>{per100(year.net_income)}</b> was left as profit
        {year.other_non_operating < 0 && visible(year.other_non_operating) ? <>, which includes <b>{per100(-year.other_non_operating)}</b> earned outside the main business (interest, investments, one-off gains)</> : null}.
      </p>
      {usable.length > 1 && <div className="chart-periods flow-years" role="group" aria-label="Fiscal year">
        {usable.map(y => <button key={y.label} type="button" className={y.label === year.label ? "active" : ""} aria-pressed={y.label === year.label} onClick={() => setPick(y.label)}>{y.label}</button>)}
      </div>}
    </div>
    <div className="flow-canvas" ref={el => { (box as any).current = el; (seenRef as any).current = el; }} onMouseLeave={() => setHover(null)}>
      <svg width={width} height={g.height} className={seen ? "flow-svg in" : "flow-svg"} role="img" key={year.label}
        aria-label={`${year.label}: revenue ${fmt(rev, currency)}, cost of revenue ${fmt(year.cost_of_revenue, currency)}, operating expenses ${fmt(year.operating_expenses, currency)}, income tax ${fmt(year.tax, currency)}, net income ${fmt(year.net_income, currency)}`}>
        <g className="flow-links">
          {g.links.map(l => <path key={l.s + l.t} d={ribbon(l, N)} fill={COLOR[l.kind]} className={linkLit(l) ? "lit" : "dim"}
            onMouseMove={e => tip(e, `${l.s}>${l.t}`, <><b>{N[l.s].label} → {N[l.t].label}</b><span>{fmt(l.value, currency)} · {pctOf(l.value, rev)} of revenue</span></>)} />)}
        </g>
        {g.nodes.map(n => {
          const last = n.col === 3, cx = n.x + NODE_W / 2;
          return <g key={n.id} className={lit(n.id) ? "flow-node lit" : "flow-node dim"}
            onMouseMove={e => tip(e, n.id, <><b>{n.label}</b><span>{fmt(n.value, currency)} · {pctOf(n.value, rev)} of revenue</span>{n.note && <small>{n.note}</small>}</>)}>
            <rect x={n.x - 4} y={n.y - 2} width={NODE_W + 8} height={n.h + 4} fill="transparent" />
            <rect x={n.x} y={n.y} width={NODE_W} height={n.h} rx={3} fill={COLOR[n.kind]} />
            {last
              ? <text x={n.x + NODE_W + 10} y={n.y + n.h / 2} dominantBaseline="middle" className="flow-label">
                  <tspan className="flow-name">{n.label}</tspan><tspan className="flow-val" x={n.x + NODE_W + 10} dy="1.25em">{fmt(n.value, currency)}</tspan><tspan className="flow-pct" dx="6">{pctOf(n.value, rev)}</tspan>
                </text>
              : <text x={n.col === 0 ? n.x : cx} y={n.y - 26} textAnchor={n.col === 0 ? "start" : "middle"} className="flow-label">
                  <tspan className={`flow-name ${n.kind}`}>{n.label}</tspan><tspan className="flow-val" x={n.col === 0 ? n.x : cx} dy="1.3em">{fmt(n.value, currency)}</tspan>{n.col > 0 && <tspan className="flow-pct" dx="6">{pctOf(n.value, rev)}</tspan>}
                </text>}
          </g>;
        })}
      </svg>
      {hover && <div className="flow-tip" style={{ left: Math.min(hover.x + 14, width - 240), top: hover.y + 14 }}>{hover.html}</div>}
    </div>
    <div className="flow-legend">
      <span><i style={{ background: COLOR.rev }} />Revenue</span>
      <span><i style={{ background: COLOR.profit }} />Profit kept</span>
      {g.nodes.some(n => n.id === "oinc") && <span><i style={{ background: COLOR.income }} />Other income</span>}
      <span><i style={{ background: COLOR.cost }} />Costs and tax</span>
      <em>Annual 10-K figures from SEC EDGAR. "Other" lines are the reported totals minus the named lines, so everything adds up.</em>
    </div>
  </div>;
}
