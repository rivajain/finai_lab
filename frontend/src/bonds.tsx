// Bond Analytics: price, duration and convexity for a bond you describe, and the real
// price/yield curve drawn against the duration-only straight line, so the convexity gap is visible.
import React, { useEffect, useState } from "react";
import { CartesianGrid, Line, LineChart, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ACCENT, InView, MUTED, TOOLTIP, activeDot, draw } from "./live";
import { notify, setScreenContext } from "./store";
import { NumberField } from "./controls";
import { fmtPrice } from "./format";

const API = (import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : "")).replace(/\/+$/, "");

type Inputs = { face: number; coupon: number; yield_rate: number; years: number; freq: number };
const DEFAULTS: Inputs = { face: 1000, coupon: 4.5, yield_rate: 4.82, years: 10, freq: 2 }; // rates in %

export function BondsLab({ Head, Metric, Card }: { Head: any; Metric: any; Card: any }) {
  const [inp, setInp] = useState<Inputs>(DEFAULTS);
  const [r, setR] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function calc(silent = false) {
    setBusy(true); setError("");
    try {
      const res = await fetch(API + "/api/bonds/price", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...inp, coupon: inp.coupon / 100, yield_rate: inp.yield_rate / 100 }),
      });
      const d = await res.json();
      if (!res.ok) throw new Error(Array.isArray(d.detail) ? d.detail.map((x: any) => `${x.loc?.slice(-1)[0]}: ${x.msg}`).join("; ") : d.detail || "Calculation failed");
      setR(d);
      setScreenContext("Bonds", "Bond", JSON.stringify({ inputs: d.inputs, price: d.price, macaulay_duration: d.macaulay_duration, modified_duration: d.modified_duration, convexity: d.convexity }));
      if (!silent) notify({ title: "Bond priced", detail: `Price ${fmtPrice(d.price)} · modified duration ${d.modified_duration.toFixed(2)}`, page: "Bonds" });
    } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }
  useEffect(() => { calc(true); }, []); // deterministic and instant: show the default bond straight away

  const field = (k: keyof Inputs, label: string, step: number) =>
    <label>{label}<NumberField step={step} value={inp[k]} onChange={e => setInp({ ...inp, [k]: Number(e.target.value) })} onKeyDown={e => e.key === "Enter" && calc()} /></label>;

  const curve = (r?.curve || []).map((p: any) => ({ ...p, y: +(p.yield * 100).toFixed(2) }));
  const y0 = r ? +(r.inputs.yield * 100).toFixed(2) : null;
  const up = r?.curve?.find((p: any) => Math.abs(p.yield - r.inputs.yield - 0.01) < 1e-9);
  const down = r?.curve?.find((p: any) => Math.abs(p.yield - r.inputs.yield + 0.01) < 1e-9);
  const lo = curve.length ? Math.min(...curve.map((p: any) => Math.min(p.price, p.duration_approx))) : 0;
  const hi = curve.length ? Math.max(...curve.map((p: any) => Math.max(p.price, p.duration_approx))) : 0;
  const pad = (hi - lo) * 0.06;

  return <>
    <Head eyebrow="MARKETS / FIXED INCOME" title="Bond Analytics" description="Deterministic pricing, duration and convexity for any plain fixed-coupon bond."
      action={<button className="primary" onClick={() => calc()} disabled={busy}>{busy ? "Calculating…" : "Calculate"}</button>} />
    <div className="card panel mc-block"><div className="valuation-controls bond-controls">
      {field("face", "Face value", 100)}{field("coupon", "Coupon rate %", 0.25)}{field("yield_rate", "Yield to maturity %", 0.05)}
      {field("years", "Years to maturity", 1)}
      <label>Coupons per year<select value={inp.freq} onChange={e => setInp({ ...inp, freq: Number(e.target.value) })}>{[1, 2, 4, 12].map(f => <option key={f} value={f}>{f}</option>)}</select></label>
    </div></div>
    {error && <div className="error-box">{error}</div>}
    <div className="grid four">
      <Metric label="Bond price" value={r ? fmtPrice(r.price) : "—"} sub={r ? `${(r.price / r.inputs.face * 100).toFixed(2)}% of face` : "Calculated"} />
      <Metric label="Macaulay duration" value={r ? r.macaulay_duration.toFixed(2) + "y" : "—"} sub="Weighted time to cash flows" />
      <Metric label="Modified duration" value={r ? r.modified_duration.toFixed(2) : "—"} sub={r ? `≈ ${r.modified_duration.toFixed(1)}% price move per 1% yield` : "Calculated"} />
      <Metric label="Convexity" value={r ? r.convexity.toFixed(2) : "—"} sub="Curvature of price/yield" />
    </div>
    <Card title="Price / yield relationship" subtitle="Exact price at each yield vs the duration-only straight line; the gap between them is convexity">
      {r && <>
        <div className="mc-legend">
          <span><i className="mc-swatch-line" style={{ background: ACCENT }} />Exact price</span>
          <span><i className="mc-swatch-line" style={{ background: MUTED }} />Duration estimate (straight line)</span>
        </div>
        <div className="chart-lg"><InView><ResponsiveContainer width="100%" height="100%" key={JSON.stringify(r.inputs)}>
          <LineChart data={curve} margin={{ top: 10, right: 18, bottom: 4, left: 4 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#222633" />
            <XAxis dataKey="y" type="number" domain={["dataMin", "dataMax"]} stroke="#697386" tick={{ fontSize: 10 }} tickFormatter={(v: any) => `${Number(v).toFixed(1)}%`} />
            <YAxis stroke="#697386" tick={{ fontSize: 10 }} width={58} domain={[Math.floor(lo - pad), Math.ceil(hi + pad)]} tickFormatter={(v: any) => fmtPrice(v, "USD", { decimals: 0 })} />
            <Tooltip {...TOOLTIP} labelFormatter={(v: any) => `Yield ${Number(v).toFixed(2)}%`}
              formatter={(v: any, name: any) => [fmtPrice(v), name]} />
            {y0 != null && <ReferenceLine x={y0} stroke={MUTED} strokeDasharray="4 4" strokeWidth={1.5} label={{ value: "Today's yield", position: "insideTopRight", fill: MUTED, fontSize: 10 }} />}
            <Line type="monotone" dataKey="duration_approx" name="Duration estimate" stroke={MUTED} strokeWidth={1.5} strokeDasharray="6 4" dot={false} activeDot={activeDot(MUTED)} {...draw(0)} />
            <Line type="monotone" dataKey="price" name="Exact price" stroke={ACCENT} strokeWidth={2.5} dot={false} activeDot={activeDot()} {...draw(1)} />
            {y0 != null && <ReferenceDot x={y0} y={r.price} r={6} fill={ACCENT} stroke="#0b0b0b" strokeWidth={2} className="live-pop" />}
          </LineChart>
        </ResponsiveContainer></InView></div>
        {up && down && <p className="mc-note">If yields rise 1 point the price falls to <b>{up.price.toFixed(2)}</b> ({((up.price / r.price - 1) * 100).toFixed(2)}%); if they fall 1 point it rises to <b>{down.price.toFixed(2)}</b> (+{((down.price / r.price - 1) * 100).toFixed(2)}%). The gain is bigger than the loss — that asymmetry is convexity.</p>}
      </>}
    </Card>
  </>;
}
