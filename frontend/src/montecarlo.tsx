// Quant lab (historical performance + Monte Carlo price paths) and the Monte Carlo DCF panel.
// Calls POST /api/quant/historical, /api/quant/montecarlo and /api/valuation/montecarlo.
import {useEffect, useMemo, useState, type ReactNode} from "react";
import {Area, Bar, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis} from "recharts";
import {CountUp, InView, useInView} from "./live";
import {notify, pageCompanies, setPageCompanies, setScreenContext, useStore} from "./store";
import { NumberField } from "./controls";
import {fmtMoney, fmtPct, fmtPrice} from "./format";

const API = (import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : "")).replace(/\/+$/, "");

// One hue (the app's rose accent) carries every distribution; reference lines use the
// secondary text gray, never a series color.
const ACCENT = "#f43f5e";
const MEDIAN = "#fb7185";
const BAR = "#e11d48";
const BAR_ACTIVE = "#fb7185";
const GRID = "#262626";
const AXIS = "#777";
const REF = "#8b95a7";
const SURFACE = "#10131a";
const tooltipBox = {background: "#0b0b0b", border: "1px solid #333", borderRadius: 8, color: "#fff", fontSize: 12, padding: "8px 10px", lineHeight: 1.6, maxWidth: 280};

// ---------------------------------------------------------------- types

type Percentiles = {p5: number; p25: number; p50: number; p75: number; p95: number};
interface HistogramBin {start: number; end: number; count: number}
interface Histogram {bins: HistogramBin[]; below_range: number; above_range: number; total: number}

interface HistoryResult {
  symbol: string; name: string; currency: string | null; retrieved_at: string; lookback: string; periods_per_year: number;
  start: {timestamp: number; price: number}; end: {timestamp: number; price: number}; years: number;
  total_return: number; annual_return: number | null; volatility: number; risk_free_rate: number; sharpe_ratio: number | null;
  max_drawdown: {value: number; peak_timestamp: number; trough_timestamp: number; recovery_timestamp: number | null};
  share_of_up_periods: number; observations: number; method: string;
  series: Array<{timestamp: number; close: number; growth_of_100: number; drawdown: number}>;
}

interface PriceResult {
  symbol: string; name: string; currency: string | null; retrieved_at: string; lookback: string; horizon_days: number;
  method: string; drift: string; seed: number; n_paths: number; steps: number; periods_per_year: number; horizon_years: number; start_price: number;
  estimation: {observations: number; historical_log_return_annual: number; sigma_annual: number; drift_standard_error_annual: number; expected_return_input: number | null};
  terminal: {mean: number; standard_error: number; percentiles: Percentiles};
  risk: {expected_return: number; median_return: number; var_95: number; cvar_95: number; prob_loss: number};
  max_drawdown: {mean: number; percentiles: Percentiles};
  bands: Array<Percentiles & {step: number; mean: number}>;
  sample_paths: number[][];
  histogram: Histogram;
  numerical_verification: {verified: boolean | null; z_score: number | null; note: string | null};
  disclaimer: string;
}

interface DcfResult {
  symbol: string; name: string | null; currency: string | null; retrieved_at: string; scenario: string;
  seed: number; n_sims: number; draws_rejected: number; acceptance_rate: number; current_price: number | null;
  deterministic: {dcf_value_per_share: number};
  value_per_share: {mean: number; standard_error: number; percentiles: Percentiles; prob_negative: number};
  prob_above_current_price: number | null;
  histogram: Histogram;
  input_distributions: Record<string, Percentiles>;
  driver_rank_correlations: Record<string, number | null>;
  assumptions: {beta_se: number; beta_se_source: string};
  numerical_verification: {verified: boolean; absolute_error: number};
  disclaimer: string;
}

// ---------------------------------------------------------------- helpers

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(API + path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data?.detail;
    // FastAPI validation errors arrive as a list of {loc, msg}.
    const message = typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map((d: {msg?: string}) => d.msg).join("; ") : "";
    throw new Error(message || `Request failed (HTTP ${res.status})`);
  }
  return data as T;
}

function money(value: number | null | undefined, currency: string | null, compact = false) {
  return compact ? fmtMoney(value, currency) : fmtPrice(value, currency);
}
const pct = (value: number | null | undefined, digits = 1) => fmtPct(value, digits);
const signedPct = (value: number | null | undefined, digits = 1) => fmtPct(value, digits, true);
const inHundred = (share: number) => (share < 0.005 ? "almost none" : share > 0.995 ? "almost all" : `about ${Math.round(share * 100)} in 100`);
const shortDate = (ts: number) => new Date(ts * 1000).toLocaleDateString(undefined, {day: "numeric", month: "short", year: "numeric"});
const clamp01 = (x: number) => Math.min(1, Math.max(0, x));
const capitalise = (t: string) => t.charAt(0).toUpperCase() + t.slice(1);

/** Round an axis range out to tidy steps (1, 2, 2.5 or 5 x a power of ten) and list its ticks. */
function niceScale(lo: number, hi: number, count = 5) {
  const raw = (hi - lo || Math.abs(hi) || 1) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(st => st >= raw - 1e-12)!;
  const a = Math.floor(lo / step + 1e-9) * step, b = Math.ceil(hi / step - 1e-9) * step;
  const ticks: number[] = [];
  for (let t = a; t <= b + step / 2; t += step) ticks.push(Math.abs(t) < step * 1e-9 ? 0 : Number(t.toPrecision(12)));  // no "-0%"
  return {domain: [a, b] as [number, number], ticks, step};
}
const pctTick = (step: number) => (v: number) => pct(v, Number.isInteger(Math.round(step * 1e6) / 1e4) ? 0 : 1);

const HORIZONS: Array<[number, string]> = [[21, "1 month"], [63, "3 months"], [126, "6 months"], [252, "1 year"], [504, "2 years"]];
const horizonLabel = (days: number) => HORIZONS.find(([d]) => d === days)?.[1] ?? `${days} trading days`;

// Percentiles in plain words, worst to best.
const OUTCOMES: Array<{key: keyof Percentiles; name: string; meaning: string}> = [
  {key: "p5", name: "Bad case", meaning: "Only 1 in 20 did worse"},
  {key: "p25", name: "Below typical", meaning: "1 in 4 did worse"},
  {key: "p50", name: "Typical", meaning: "Half did better, half worse"},
  {key: "p75", name: "Above typical", meaning: "1 in 4 did better"},
  {key: "p95", name: "Good case", meaning: "Only 1 in 20 did better"},
];

/** Elapsed milliseconds of a one-off animation, restarted whenever `key` changes or replay() is called.
 *  Jumps straight to the end when the user prefers reduced motion. */
function usePlayback(key: unknown, total: number, hold = false) {
  const reduce = typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const [elapsed, setElapsed] = useState(total);
  const [nonce, setNonce] = useState(0);
  useEffect(() => {
    if (key == null || reduce) { setElapsed(total); return; }
    if (hold) { setElapsed(0); return; } // wait (on the first frame) until the chart is visible
    let frame = 0;
    const start = performance.now();
    const tick = (now: number) => {
      const e = now - start;
      setElapsed(Math.min(e, total));
      if (e < total) frame = requestAnimationFrame(tick);
    };
    setElapsed(0);
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [key, nonce, total, reduce, hold]);
  return {elapsed, playing: elapsed < total, replay: () => setNonce(n => n + 1), nonce, reduce};
}

// ---------------------------------------------------------------- small pieces

function Panel(p: {title: string; subtitle?: string; action?: ReactNode; children: ReactNode}) {
  return <section data-panel-title={p.title} className="card panel mc-block"><div className="panel-head mc-panel-head"><div><h3>{p.title}</h3>{p.subtitle && <span>{p.subtitle}</span>}</div>{p.action}</div>{p.children}</section>;
}
function Tile(p: {label: string; value: string; sub: string}) {
  return <div className="metric card"><span>{p.label}</span><b><CountUp value={p.value}/></b><small className="mc-sub">{p.sub}</small></div>;
}
function SectionTitle(p: {title: string; text: string}) {
  return <div className="mc-section"><h2>{p.title}</h2><p>{p.text}</p></div>;
}
function Swatch({opacity, line, thin}: {opacity?: number; line?: boolean; thin?: boolean}) {
  return line ? <i className="mc-swatch-line" style={{background: thin ? ACCENT : MEDIAN, height: thin ? 1 : 2, opacity: thin ? 0.6 : 1}}/> : <i className="mc-swatch" style={{background: ACCENT, opacity}}/>;
}

/** Bar with a rounded top that grows slightly and lightens while hovered. */
function HoverBar(props: {x?: number; y?: number; width?: number; height?: number; index?: number; activeIndex: number | null; fill?: string}) {
  const {x = 0, y = 0, width = 0, height = 0, index, activeIndex, fill} = props;
  if (!(width > 0) || !(height > 0)) return <g/>;
  const r = Math.min(4, width / 2, height);
  const d = `M${x},${y + height} L${x},${y + r} Q${x},${y} ${x + r},${y} L${x + width - r},${y} Q${x + width},${y} ${x + width},${y + r} L${x + width},${y + height} Z`;
  const active = index === activeIndex;
  return <path d={d} fill={active ? BAR_ACTIVE : fill} style={{
    transformBox: "fill-box", transformOrigin: "50% 100%",
    transform: active ? "scale(1.3, 1.05)" : "scale(1, 1)",
    transition: "transform 160ms ease-out, fill 160ms ease-out",
  }}/>;
}

// ---------------------------------------------------------------- histogram

interface RefMark {value: number; label: string; dash: string}
interface Wording {noun: string; here: string; lower: string; higher: string}

function DistributionChart({histogram, currency, refs, words, animKey, growDelay = 0, animate = true}: {
  histogram: Histogram; currency: string | null; refs: RefMark[]; words: Wording; animKey?: number; growDelay?: number; animate?: boolean;
}) {
  const [active, setActive] = useState<number | null>(null);
  const bins = histogram.bins;
  const data = useMemo(() => {
    let below = histogram.below_range;
    return bins.map(b => {
      const row = {mid: (b.start + b.end) / 2, share: b.count / histogram.total, lowerShare: below / histogram.total, ...b};
      below += b.count;
      return row;
    });
  }, [histogram, bins]);
  const lo = bins[0].start, hi = bins[bins.length - 1].end;
  // Headroom above the tallest bar keeps the reference labels clear of the bars.
  const y = niceScale(0, Math.max(...data.map(d => d.share)) * 1.2, 4);
  // Keep reference labels apart and inside the plot: with two lines, the lower one is labelled on its
  // left and the higher on its right; a single line is labelled on the side with more room.
  // Recharts draws "insideTopRight" to the LEFT of a vertical line and "insideTopLeft" to its right.
  const visible = refs.filter(r => r.value >= lo && r.value <= hi).sort((a, b) => a.value - b.value);
  const LEFT = "insideTopRight" as const, RIGHT = "insideTopLeft" as const;
  const side = (value: number, i: number) => visible.length > 1 ? (i === 0 ? LEFT : RIGHT) : (value - lo) / (hi - lo) > 0.5 ? LEFT : RIGHT;
  const outside = histogram.below_range + histogram.above_range;
  return <>
    <div className="mc-chart">
      <InView><ResponsiveContainer width="100%" height="100%">
        <ComposedChart key={animKey} data={data} margin={{top: 22, right: 16, bottom: 4, left: 0}}
          onMouseMove={(s: {isTooltipActive?: boolean; activeTooltipIndex?: number}) => setActive(s?.isTooltipActive && s.activeTooltipIndex != null ? s.activeTooltipIndex : null)}
          onMouseLeave={() => setActive(null)}>
          <CartesianGrid stroke={GRID} vertical={false}/>
          <XAxis type="number" dataKey="mid" domain={[lo, hi]} stroke={AXIS} tick={{fontSize: 10}} tickFormatter={v => money(v, currency, true)} tickCount={7}/>
          <YAxis stroke={AXIS} tick={{fontSize: 10}} domain={y.domain} ticks={y.ticks} tickFormatter={pctTick(y.step)} width={44}/>
          <Tooltip cursor={false} content={({active: on, payload}) => {
            if (!on || !payload?.length) return null;
            const b = payload[0].payload as HistogramBin & {share: number; lowerShare: number};
            return <div style={tooltipBox}>
              <b>{money(b.start, currency)} – {money(b.end, currency)}</b>
              <div>{b.count.toLocaleString()} of {histogram.total.toLocaleString()} {words.noun} ({pct(b.share)}) {words.here}</div>
              <div style={{color: REF}}>{pct(b.lowerShare, 0)} {words.lower} · {pct(1 - b.lowerShare - b.share, 0)} {words.higher}</div>
            </div>;
          }}/>
          <Bar dataKey="share" fill={BAR} maxBarSize={24} shape={(p: object) => <HoverBar {...p} activeIndex={active}/>}
            isAnimationActive={animate} animationBegin={growDelay} animationDuration={700} animationEasing="ease-out"/>
          {visible.map((r, i) => <ReferenceLine key={r.label} x={r.value} stroke={REF} strokeWidth={1.5} strokeDasharray={r.dash} ifOverflow="discard"
            label={{value: `${r.label} ${money(r.value, currency)}`, position: side(r.value, i), fill: REF, fontSize: 10, offset: 6}}/>)}
        </ComposedChart>
      </ResponsiveContainer></InView>
    </div>
    <p className="mc-note">
      Shows the middle 99% of {histogram.total.toLocaleString()} {words.noun}{outside > 0 ? `; ${outside.toLocaleString()} extreme ones are off the chart` : ""}. Hover a bar for details.
      {refs.filter(r => !visible.includes(r)).map(r => ` ${r.label} (${money(r.value, currency)}) is outside this range.`).join("")}
    </p>
  </>;
}

// ---------------------------------------------------------------- what happened (historical)

function sharpeWord(s: number | null) {
  if (s == null) return "Not available";
  return s >= 1 ? "Strong" : s >= 0.5 ? "Fair" : s >= 0 ? "Weak" : "Worse than cash";
}

function HistorySection({h}: {h: HistoryResult}) {
  const dd = h.max_drawdown;
  const span = h.years >= 1.5 ? `${h.years.toFixed(1)} years` : `${Math.round(h.years * 12)} months`;
  const series = h.series.map(p => ({...p, date: shortDate(p.timestamp)}));
  const ddScale = niceScale(Math.min(dd.value, -0.01), 0, 4);
  return <>
    <div className="mc-summary">
      Over the past {span}, {h.name} went from <b>{money(h.start.price, h.currency)}</b> to <b>{money(h.end.price, h.currency)}</b>:
      {" "}<b>{signedPct(h.total_return)}</b> in total, or <b>{signedPct(h.annual_return)}</b> a year.
      Along the way its biggest fall from a high was <b>{pct(Math.abs(dd.value))}</b>, and {pct(h.share_of_up_periods, 0)} of {h.periods_per_year === 52 ? "weeks" : "days"} closed higher.
    </div>
    <div className="grid four">
      <Tile label="Annual return" value={signedPct(h.annual_return)} sub={`Average yearly growth over ${span}`}/>
      <Tile label="Sharpe ratio" value={h.sharpe_ratio == null ? "—" : `${h.sharpe_ratio.toFixed(2)} · ${sharpeWord(h.sharpe_ratio)}`} sub={`Reward per unit of risk, after the ${pct(h.risk_free_rate)} risk-free rate`}/>
      <Tile label="Volatility" value={pct(h.volatility)} sub="How much the price typically swings in a year"/>
      <Tile label="Max drawdown" value={pct(dd.value)} sub={`High ${shortDate(dd.peak_timestamp)} → low ${shortDate(dd.trough_timestamp)}${dd.value < 0 ? (dd.recovery_timestamp ? `, recovered ${shortDate(dd.recovery_timestamp)}` : ", not yet recovered") : ""}`}/>
    </div>
    <div className="grid mc-grid">
      <Panel title="Cumulative performance" subtitle={`What $100 invested ${shortDate(h.start.timestamp)} became · Yahoo Finance closes`}>
        <div className="mc-chart">
          <InView><ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={series} margin={{top: 8, right: 16, bottom: 4, left: 0}}>
              <defs><linearGradient id="mcGrowth" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={ACCENT} stopOpacity={0.18}/><stop offset="100%" stopColor={ACCENT} stopOpacity={0}/></linearGradient></defs>
              <CartesianGrid stroke={GRID} vertical={false}/>
              <XAxis dataKey="date" stroke={AXIS} tick={{fontSize: 10}} minTickGap={40}/>
              <YAxis stroke={AXIS} tick={{fontSize: 10}} domain={["auto", "auto"]} tickFormatter={v => `$${Math.round(v)}`} width={48}/>
              <Tooltip cursor={{stroke: REF, strokeWidth: 1}} content={({active, payload}) => {
                if (!active || !payload?.length) return null;
                const p = payload[0].payload as {date: string; growth_of_100: number; close: number};
                return <div style={tooltipBox}><b>{p.date}</b><div>$100 had become ${p.growth_of_100.toFixed(2)}</div><div style={{color: REF}}>Share price {money(p.close, h.currency)}</div></div>;
              }}/>
              <ReferenceLine y={100} stroke={REF} strokeWidth={1.5} strokeDasharray="6 4" label={{value: "Start $100", position: "insideBottomLeft", fill: REF, fontSize: 10}}/>
              <Area dataKey="growth_of_100" stroke={ACCENT} strokeWidth={2} fill="url(#mcGrowth)" dot={false} activeDot={{r: 4, stroke: SURFACE, strokeWidth: 2}} animationDuration={900}/>
            </ComposedChart>
          </ResponsiveContainer></InView>
        </div>
      </Panel>
      <Panel title="Falls from the previous high" subtitle="How far below its best price so far the stock was on each day">
        <div className="mc-chart">
          <InView><ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={series} margin={{top: 8, right: 16, bottom: 4, left: 0}}>
              <CartesianGrid stroke={GRID} vertical={false}/>
              <XAxis dataKey="date" stroke={AXIS} tick={{fontSize: 10}} minTickGap={40}/>
              <YAxis stroke={AXIS} tick={{fontSize: 10}} domain={ddScale.domain} ticks={ddScale.ticks} tickFormatter={pctTick(ddScale.step)} width={44}/>
              <Tooltip cursor={{stroke: REF, strokeWidth: 1}} content={({active, payload}) => {
                if (!active || !payload?.length) return null;
                const p = payload[0].payload as {date: string; drawdown: number};
                return <div style={tooltipBox}><b>{p.date}</b><div>{p.drawdown < 0 ? `${pct(-p.drawdown)} below its previous high` : "At a new high"}</div></div>;
              }}/>
              <Area dataKey="drawdown" stroke={ACCENT} strokeWidth={2} fill={ACCENT} fillOpacity={0.1} dot={false} activeDot={{r: 4, stroke: SURFACE, strokeWidth: 2}} animationDuration={900}/>
            </ComposedChart>
          </ResponsiveContainer></InView>
        </div>
      </Panel>
    </div>
    <details className="mc-details"><summary>Technical details</summary>
      <p>{h.observations} {h.periods_per_year === 52 ? "weekly" : "daily"} returns. {h.method} Risk-free rate {pct(h.risk_free_rate, 2)} (10-year Treasury yield). Retrieved {h.retrieved_at}.</p>
    </details>
  </>;
}

// ---------------------------------------------------------------- what could happen (Monte Carlo price paths)

const MAX_CELLS = 5_000_000; // same limit as backend/app/montecarlo.py
const PATH_OPTIONS = [1000, 5000, 10000, 15000];
// Animation timeline (ms): sample paths draw in a stagger, then the percentile bands fade in.
const STAGGER = 900, DRAW = 1300, BANDS_AT = STAGGER + DRAW, FADE = 600, TOTAL = BANDS_AT + FADE;

function FanChart({r}: {r: PriceResult}) {
  const [chartRef, seen] = useInView<HTMLDivElement>();
  const {elapsed, playing, replay, nonce, reduce} = usePlayback(r, TOTAL, !seen);
  const unit = r.periods_per_year === 52 ? "Week" : "Day";
  const n = r.bands.length, count = r.sample_paths.length;
  const fade = clamp01((elapsed - BANDS_AT) / FADE);

  const data = useMemo(() => {
    // How many points of each sample path are drawn so far.
    const shown = r.sample_paths.map((_, i) => {
      const f = clamp01((elapsed - (i / count) * STAGGER) / DRAW);
      return f <= 0 ? 0 : 1 + Math.floor(f * (n - 1));
    });
    return r.bands.map((b, j) => {
      const row: Record<string, unknown> = {...b, outer: [b.p5, b.p95], inner: [b.p25, b.p75]};
      r.sample_paths.forEach((path, i) => { row[`s${i}`] = j < shown[i] ? path[j] : null; });
      return row;
    });
  }, [r, elapsed, n, count]);

  // Fixed axis range so it does not jump while paths are drawn.
  const domain = useMemo(() => {
    const values = [...r.bands.flatMap(b => [b.p5, b.p95]), ...r.sample_paths.flat()];
    const scale = niceScale(Math.min(...values), Math.max(...values), 5);
    return {domain: [Math.max(0, scale.domain[0]), scale.domain[1]] as [number, number], ticks: scale.ticks.filter(t => t >= 0)};
  }, [r]);

  return <Panel title={`${r.name}: possible price paths`} subtitle={`${horizonLabel(r.horizon_days)} ahead · ${r.n_paths.toLocaleString()} simulated paths`}
    action={!reduce && <button className="secondary" onClick={replay} disabled={playing}>{playing ? "Drawing…" : "Replay animation"}</button>}>
    <div className="mc-legend">
      <span><Swatch line thin/>{playing && fade === 0 ? `Drawing ${count} of the ${r.n_paths.toLocaleString()} paths…` : `${count} sample paths`}</span>
      <span style={{opacity: fade}}><Swatch opacity={0.14}/>9 in 10 paths stay in this range</span>
      <span style={{opacity: fade}}><Swatch opacity={0.32}/>Half stay in this range</span>
      <span style={{opacity: fade}}><Swatch line/>Typical path</span>
    </div>
    <div className="mc-chart" ref={chartRef}>
      <InView><ResponsiveContainer width="100%" height="100%">
        <ComposedChart key={nonce} data={data} margin={{top: 8, right: 16, bottom: 4, left: 0}}>
          <CartesianGrid stroke={GRID} vertical={false}/>
          <XAxis type="number" dataKey="step" domain={[0, r.steps]} stroke={AXIS} tick={{fontSize: 10}} tickCount={7}
            label={{value: `${unit === "Day" ? "Trading days" : "Weeks"} from today`, position: "insideBottomRight", offset: -2, fill: AXIS, fontSize: 10}}/>
          <YAxis stroke={AXIS} tick={{fontSize: 10}} domain={domain.domain} ticks={domain.ticks} allowDataOverflow tickFormatter={v => money(v, r.currency, true)} width={58}/>
          <Tooltip cursor={{stroke: REF, strokeWidth: 1}} content={({active, payload}) => {
            if (!active || !payload?.length || fade < 1) return null;
            const b = payload[0].payload as Percentiles & {step: number};
            return <div style={tooltipBox}>
              <b>{unit} {b.step}</b>
              <div>Typical price: {money(b.p50, r.currency)}</div>
              <div>9 in 10 paths: {money(b.p5, r.currency)} – {money(b.p95, r.currency)}</div>
              <div>Half of paths: {money(b.p25, r.currency)} – {money(b.p75, r.currency)}</div>
            </div>;
          }}/>
          <Area dataKey="outer" stroke="none" fill={ACCENT} fillOpacity={0.14 * fade} isAnimationActive={false} activeDot={false}/>
          <Area dataKey="inner" stroke="none" fill={ACCENT} fillOpacity={0.32 * fade} isAnimationActive={false} activeDot={false}/>
          {r.sample_paths.map((_, i) => <Line key={i} dataKey={`s${i}`} stroke={ACCENT} strokeWidth={1} strokeOpacity={0.6 - 0.38 * fade}
            dot={false} activeDot={false} isAnimationActive={false} connectNulls={false}/>)}
          <Line dataKey="p50" stroke={MEDIAN} strokeWidth={2} strokeOpacity={fade} dot={false} isAnimationActive={false}
            activeDot={fade < 1 ? false : {r: 4, stroke: SURFACE, strokeWidth: 2}}/>
          <ReferenceLine y={r.start_price} stroke={REF} strokeWidth={1.5} strokeDasharray="6 4"
            label={{value: `Today ${money(r.start_price, r.currency)}`, position: "insideBottomRight", fill: REF, fontSize: 10}}/>
        </ComposedChart>
      </ResponsiveContainer></InView>
    </div>
    <p className="mc-note">Each faint line is one possible future. The shaded bands show where most of the {r.n_paths.toLocaleString()} paths fall at each point in time.</p>
  </Panel>;
}

function PriceSection({r}: {r: PriceResult}) {
  const h = horizonLabel(r.horizon_days);
  const p = r.terminal.percentiles;
  const reduce = typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  return <>
    <div className="mc-summary">
      We simulated <b>{r.n_paths.toLocaleString()}</b> possible paths for {r.name}'s share price over the next <b>{h}</b>, starting from today's <b>{money(r.start_price, r.currency)}</b>.
      {" "}In a typical outcome it ends around <b>{money(p.p50, r.currency)}</b> ({signedPct(r.risk.median_return)}).
      {" "}<b>9 in 10</b> paths end between <b>{money(p.p5, r.currency)}</b> and <b>{money(p.p95, r.currency)}</b>,
      {" "}and <b>{inHundred(r.risk.prob_loss)}</b> end below today's price.
    </div>
    <div className="grid four">
      <Tile label={`Typical price in ${h}`} value={money(p.p50, r.currency)} sub={`${signedPct(r.risk.median_return)} from ${money(r.start_price, r.currency)} today`}/>
      <Tile label="Chance of losing money" value={pct(r.risk.prob_loss, 0)} sub={`Share of paths ending below today's price`}/>
      <Tile label="Bad case loss (1 in 20)" value={pct(r.risk.var_95)} sub="1 in 20 paths lose more than this (Value at Risk)"/>
      <Tile label="Average loss when it goes badly" value={pct(r.risk.cvar_95)} sub="Average of the worst 1 in 20 paths (Expected Shortfall)"/>
    </div>
    <div className="grid mc-grid">
      <FanChart r={r}/>
      <Panel title={`Where the price ends in ${h}`} subtitle="Each bar is a price range; its height is the share of paths that ended there">
        <DistributionChart key={r.seed} histogram={r.histogram} currency={r.currency} animate={!reduce} growDelay={reduce ? 0 : BANDS_AT}
          refs={[{value: r.start_price, label: "Today", dash: "6 4"}]}
          words={{noun: "paths", here: "ended in this range", lower: "ended lower", higher: "ended higher"}}/>
      </Panel>
    </div>
    <Panel title="Outcomes in plain words" subtitle="Each column is ranked on its own, so a row is not one single path">
      <div className="forecast-table-wrap"><table className="forecast-table">
        <thead><tr><th>Outcome</th><th className="mc-left">What it means</th><th>Price in {h}</th><th>Gain or loss</th><th>Biggest fall along the way</th></tr></thead>
        <tbody>{OUTCOMES.map(o => <tr key={o.key} className={o.key === "p50" ? "mc-row-typical" : undefined}>
          <td>{o.name}</td><td className="mc-meaning">{o.meaning}</td>
          <td>{money(p[o.key], r.currency)}</td><td>{signedPct(p[o.key] / r.start_price - 1)}</td><td>{pct(r.max_drawdown.percentiles[o.key])}</td>
        </tr>)}</tbody>
      </table></div>
      {r.drift === "historical" && <div className="mc-warning">
        These paths assume the stock keeps growing at its past rate ({signedPct(r.estimation.historical_log_return_annual)} a year), but one {r.lookback === "5y" ? "5-year" : "year's"} history only pins that rate down to about ±{pct(r.estimation.drift_standard_error_annual, 0)}.
        Set <b>Expected return</b> to the risk-free rate or your own estimate to see how much the picture depends on it.
      </div>}
      <details className="mc-details"><summary>Technical details</summary>
        <p>
          Model: {r.method} · drift: {r.drift.replace("_", "-")} · {r.estimation.observations} {r.lookback === "5y" ? "weekly" : "daily"} returns · volatility {pct(r.estimation.sigma_annual)} a year · seed {r.seed}.
          {" "}Rows are the 5th, 25th, 50th, 75th and 95th percentiles of each column.
          {" "}Numerical check: {r.numerical_verification.verified == null ? "not applicable" : r.numerical_verification.verified ? "PASS" : "CHECK"}
          {r.numerical_verification.z_score != null ? ` (simulated mean ${Math.abs(r.numerical_verification.z_score).toFixed(2)} standard errors from its closed form).` : ` (${r.numerical_verification.note})`}
          {" "}{r.disclaimer} Retrieved {r.retrieved_at}.
        </p>
      </details>
    </Panel>
  </>;
}

/** The Quant page body: one set of controls, then "What happened" and "What could happen". */
export function QuantLab() {
  const [symbol, setSymbol] = useState("AAPL");
  const [lookback, setLookback] = useState("1y");
  const [horizon, setHorizon] = useState(252);
  const [nPaths, setNPaths] = useState(10000);
  const [method, setMethod] = useState("bootstrap");
  const [drift, setDrift] = useState("historical");
  const [expectedReturn, setExpectedReturn] = useState(8);
  const [seed, setSeed] = useState("");
  const [loading, setLoading] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [priceError, setPriceError] = useState("");
  const [history, setHistory] = useState<HistoryResult | null>(null);
  const [result, setResult] = useState<PriceResult | null>(null);
  // The sidebar card's × clears this tab's results too.
  const has = useStore(st => pageCompanies(st, "Quant").length > 0);
  useEffect(() => { if (!has) { setHistory(null); setResult(null); setHistoryError(""); setPriceError(""); } }, [has]);

  // Mirror the backend's paths x steps budget so the menu never offers a run it would reject.
  const steps = lookback === "5y" ? Math.max(1, Math.round(horizon / 5)) : horizon;
  const fits = (k: number) => k * steps <= MAX_CELLS;
  const paths = fits(nPaths) ? nPaths : Math.max(...PATH_OPTIONS.filter(fits));

  async function run() {
    if (!symbol.trim()) return;
    setLoading(true); setHistoryError(""); setPriceError("");
    const [hist, sim] = await Promise.allSettled([
      postJson<HistoryResult>("/api/quant/historical", {symbol, lookback}),
      postJson<PriceResult>("/api/quant/montecarlo", {
        symbol, lookback, horizon_days: horizon, n_paths: paths, method, drift,
        ...(drift === "custom" ? {expected_return: expectedReturn / 100} : {}),
        ...(seed.trim() ? {seed: Number(seed)} : {}),
      }),
    ]);
    if (hist.status === "fulfilled") setHistory(hist.value); else { setHistory(null); setHistoryError(String(hist.reason?.message || hist.reason)); }
    if (sim.status === "fulfilled") setResult(sim.value); else { setResult(null); setPriceError(String(sim.reason?.message || sim.reason)); }
    setLoading(false);
    const sym = symbol.toUpperCase().trim();
    setPageCompanies("Quant", hist.status === "fulfilled" || sim.status === "fulfilled" ? [{symbol: (sim.status === "fulfilled" && (sim.value as any).symbol) || sym}] : null);
    if (hist.status === "fulfilled") {
      const h = hist.value as any;
      setScreenContext("Quant", "Historical performance", JSON.stringify({symbol: sym, lookback, start: h.start, end: h.end, total_return: h.total_return, annual_return: h.annual_return, volatility: h.volatility, sharpe_ratio: h.sharpe_ratio, max_drawdown: h.max_drawdown}));
    }
    if (sim.status === "fulfilled") {
      const r = sim.value as any;
      setScreenContext("Quant", "Monte Carlo price simulation", JSON.stringify({symbol: r.symbol, start_price: r.start_price, horizon_days: r.horizon_days, n_paths: r.n_paths, method: r.method, drift: r.drift, terminal_percentiles: r.terminal?.percentiles, risk: r.risk, max_drawdown: r.max_drawdown}));
      notify({title: `Simulation ready · ${r.symbol}`, detail: `${r.n_paths.toLocaleString()} paths · ${Math.round(r.risk.prob_loss * 100)}% chance of a loss over ${r.horizon_days} trading days`, page: "Quant"});
    } else {
      notify({title: `Simulation failed · ${sym}`, detail: String((sim as any).reason?.message || ""), kind: "error", page: "Quant"});
    }
  }

  return <>
    <Panel title="Choose a stock" subtitle="One run fills both sections: what happened in the past, and what could happen next"
      action={<button className="primary" onClick={run} disabled={loading}>{loading ? "Running..." : "Run analysis"}</button>}>
      <div className="forecast-controls">
        <label>Ticker<input value={symbol} onChange={e => setSymbol(e.target.value.toUpperCase())} onKeyDown={e => e.key === "Enter" && run()}/></label>
        <label>Past data<select value={lookback} onChange={e => setLookback(e.target.value)}><option value="1y">Last year, daily</option><option value="5y">Last 5 years, weekly</option></select></label>
        <label>Look ahead<select value={horizon} onChange={e => setHorizon(Number(e.target.value))}>{HORIZONS.map(([d, label]) => <option key={d} value={d}>{label}</option>)}</select></label>
        <label>Paths<select value={paths} onChange={e => setNPaths(Number(e.target.value))}>{PATH_OPTIONS.map(k => <option key={k} value={k} disabled={!fits(k)}>{k.toLocaleString()}{fits(k) ? "" : " (too many for this horizon)"}</option>)}</select></label>
        <label>Model<select value={method} onChange={e => setMethod(e.target.value)}><option value="bootstrap">Replay past days (bootstrap)</option><option value="gbm">Bell curve (GBM)</option><option value="student_t">Fat tails (Student-t)</option></select></label>
        <label>Expected return<select value={drift} onChange={e => setDrift(e.target.value)}><option value="historical">Same as the past</option><option value="risk_neutral">Risk-free rate</option><option value="custom">My own</option></select></label>
        {drift === "custom" && <label>Return % a year<NumberField step="0.5" value={expectedReturn} onChange={e => setExpectedReturn(Number(e.target.value))}/></label>}
        <label>Seed (optional)<NumberField min={0} placeholder="random" value={seed} onChange={e => setSeed(e.target.value)}/></label>
      </div>
      {!history && !result && !historyError && !priceError && <div className="empty-state">Choose a ticker and click <b>Run analysis</b>.</div>}
    </Panel>

    {(history || historyError) && <SectionTitle title="What happened" text="Real past performance from Yahoo Finance prices."/>}
    {historyError && <div className="error-box">{historyError}</div>}
    {history && <HistorySection h={history}/>}

    {(result || priceError) && <SectionTitle title="What could happen" text="A Monte Carlo simulation: thousands of possible futures built from the stock's past behaviour. It shows a range, not a prediction."/>}
    {priceError && <div className="error-box">{priceError}</div>}
    {result && <PriceSection r={result}/>}
  </>;
}

// ---------------------------------------------------------------- Monte Carlo DCF (Valuation page)

const DRIVER_LABELS: Record<string, string> = {
  average_growth: "Cash-flow growth", terminal_growth: "Long-term growth", wacc: "Discount rate (WACC)",
  beta: "Beta", market_return: "Market return", cost_of_debt: "Cost of debt",
};
const DRIVER_IN_SENTENCE: Record<string, string> = {
  average_growth: "cash-flow growth", terminal_growth: "long-term growth", wacc: "discount rate (WACC)",
  beta: "beta", market_return: "market return", cost_of_debt: "cost of debt",
};
const strength = (rho: number) => {
  const a = Math.abs(rho);
  return a >= 0.5 ? "Strong" : a >= 0.25 ? "Moderate" : a >= 0.1 ? "Weak" : "Little";
};

interface DcfProps {symbol: string; model: string; growth: number; tg: number; marketReturn: number; kd: number; pe: number; scenario: string; page?: string}

export function DcfMonteCarlo(p: DcfProps) {
  const [nSims, setNSims] = useState(10000);
  const [growthSd, setGrowthSd] = useState(3);
  const [yearSd, setYearSd] = useState(2);
  const [tgSd, setTgSd] = useState(0.5);
  const [corr, setCorr] = useState(0.5);
  const [mrSd, setMrSd] = useState(1.5);
  const [seed, setSeed] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<DcfResult | null>(null);
  const has = useStore(st => pageCompanies(st, p.page || "Valuation").length > 0);
  useEffect(() => { if (!has) { setResult(null); setError(""); } }, [has]);
  const reduce = typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

  async function run() {
    setLoading(true); setError("");
    try {
      const res = await postJson<DcfResult>("/api/valuation/montecarlo", {
        symbol: p.symbol, model: p.model, revenue_growth: p.growth / 100, terminal_growth: p.tg / 100,
        market_return: p.marketReturn / 100, cost_of_debt: p.kd / 100, exit_pe: p.pe, forecast_years: 5, scenario: p.scenario,
        n_sims: nSims, growth_sd: growthSd / 100, growth_year_sd: yearSd / 100, terminal_growth_sd: tgSd / 100,
        growth_terminal_corr: corr, market_return_sd: mrSd / 100,
        ...(seed.trim() ? {seed: Number(seed)} : {}),
      });
      setResult(res);
      const d = res as any, page = p.page || "Valuation", vps = d.value_per_share;
      setPageCompanies(page, [{symbol: p.symbol}]);
      setScreenContext(page, "Monte Carlo DCF", JSON.stringify({symbol: p.symbol, n_sims: d.n_sims, value_per_share: vps, prob_above_current_price: d.prob_above_current_price, driver_rank_correlations: d.driver_rank_correlations}));
      notify({title: `Monte Carlo DCF ready · ${p.symbol.toUpperCase()}`, detail: `Typical value ${Number(vps?.percentiles?.p50).toFixed(2)} · ${Math.round((d.prob_above_current_price ?? 0) * 100)}% of runs above today's price`, page});
    } catch (e) {
      setError(e instanceof Error ? e.message : "Simulation failed");
      notify({title: "Monte Carlo DCF failed", detail: e instanceof Error ? e.message : undefined, kind: "error", page: p.page || "Valuation"});
    } finally {
      setLoading(false);
    }
  }

  const r = result;
  const v = r?.value_per_share;
  const rows = r ? Object.keys(DRIVER_LABELS)
    .map(key => ({key, rho: r.driver_rank_correlations[key], dist: r.input_distributions[key]}))
    .sort((a, b) => Math.abs(b.rho ?? 0) - Math.abs(a.rho ?? 0)) : [];
  const fmtInput = (key: string, x: number) => key === "beta" ? x.toFixed(2) : pct(x, 2);

  return <Panel title="Monte Carlo DCF" subtitle="Re-runs the DCF above thousands of times with uncertain inputs, centred on the assumptions you set above"
    action={<button className="primary" onClick={run} disabled={loading}>{loading ? "Simulating..." : "Run Monte Carlo"}</button>}>
    <div className="valuation-controls mc-controls">
      <label>Number of runs<select value={nSims} onChange={e => setNSims(Number(e.target.value))}>{[2000, 10000, 25000].map(k => <option key={k} value={k}>{k.toLocaleString()}</option>)}</select></label>
      <label>Growth uncertainty ± %<NumberField step="0.5" min={0} value={growthSd} onChange={e => setGrowthSd(Number(e.target.value))}/></label>
      <label>Year-to-year noise ± %<NumberField step="0.5" min={0} value={yearSd} onChange={e => setYearSd(Number(e.target.value))}/></label>
      <label>Long-term growth ± %<NumberField step="0.1" min={0} value={tgSd} onChange={e => setTgSd(Number(e.target.value))}/></label>
      <label>Growth / long-term link (−1 to 1)<NumberField step="0.1" min={-1} max={1} value={corr} onChange={e => setCorr(Number(e.target.value))}/></label>
      <label>Market return ± %<NumberField step="0.5" min={0} value={mrSd} onChange={e => setMrSd(Number(e.target.value))}/></label>
      <label>Seed (optional)<NumberField min={0} placeholder="random" value={seed} onChange={e => setSeed(e.target.value)}/></label>
    </div>
    <p className="mc-note">"±" is how far each input typically strays from your assumption (one standard deviation). Beta strays by its own measured uncertainty.</p>
    {error && <div className="error-box">{error}</div>}

    {r && v && <>
      <div className="mc-summary" style={{marginTop: 16}}>
        We re-ran the DCF <b>{r.n_sims.toLocaleString()}</b> times with uncertain growth and discount rates.
        {" "}A typical run values {r.name || r.symbol} at <b>{money(v.percentiles.p50, r.currency)}</b> a share, and <b>9 in 10</b> runs fall between <b>{money(v.percentiles.p5, r.currency)}</b> and <b>{money(v.percentiles.p95, r.currency)}</b>.
        {r.prob_above_current_price != null && r.current_price != null && <>
          {" "}<b>{capitalise(inHundred(r.prob_above_current_price))}</b> runs value the share above today's price of {money(r.current_price, r.currency)},
          {" "}so on these assumptions {r.prob_above_current_price >= 0.5 ? "most runs say the share is worth more than it costs" : "most runs say the share is worth less than it costs"}.
        </>}
      </div>
      <div className="grid four mc-tiles">
        <Tile label="Typical value per share" value={money(v.percentiles.p50, r.currency)} sub={`Single DCF above: ${money(r.deterministic.dcf_value_per_share, r.currency)}`}/>
        <Tile label="Likely range (9 in 10 runs)" value={`${money(v.percentiles.p5, r.currency)} – ${money(v.percentiles.p95, r.currency)}`} sub="Bad case to good case"/>
        <Tile label="Runs above today's price" value={pct(r.prob_above_current_price, 0)} sub={`Today's price ${money(r.current_price, r.currency)}`}/>
        <Tile label="Average value per share" value={money(v.mean, r.currency)} sub={v.mean > v.percentiles.p50 * 1.01 ? "Above the typical value: a few very high runs pull it up" : "Across all runs"}/>
      </div>
      <DistributionChart key={r.seed} histogram={r.histogram} currency={r.currency} animate={!reduce}
        refs={[...(r.current_price != null ? [{value: r.current_price, label: "Today's price", dash: "6 4"}] : []), {value: r.deterministic.dcf_value_per_share, label: "Single DCF", dash: "2 3"}]}
        words={{noun: "runs", here: "valued the share in this range", lower: "gave a lower value", higher: "gave a higher value"}}/>
      <div className="forecast-table-wrap"><table className="forecast-table">
        <thead><tr><th>What moves the value most</th><th>Range tried (9 in 10 runs)</th><th className="mc-left">Effect on value</th></tr></thead>
        <tbody>{rows.map(row => <tr key={row.key}>
          <td>{DRIVER_LABELS[row.key]}</td>
          <td>{row.dist ? `${fmtInput(row.key, row.dist.p5)} – ${fmtInput(row.key, row.dist.p95)}` : "—"}</td>
          <td className="mc-meaning">{row.rho == null ? "Held fixed" : strength(row.rho) === "Little" ? "Little effect either way" : `${strength(row.rho)}: higher ${DRIVER_IN_SENTENCE[row.key]} ${row.rho >= 0 ? "raises" : "lowers"} the value`}</td>
        </tr>)}</tbody>
      </table></div>
      <details className="mc-details"><summary>Technical details</summary>
        <p>
          Rank correlations with value: {rows.map(row => `${DRIVER_LABELS[row.key]} ${row.rho == null ? "n/a" : row.rho.toFixed(2)}`).join(" · ")}.
          {" "}Mean {money(v.mean, r.currency)} ± {money(v.standard_error, r.currency)} standard error. {r.draws_rejected.toLocaleString()} draws rejected (WACC within 1% of terminal growth).
          {" "}Beta ± {r.assumptions.beta_se.toFixed(3)} ({r.assumptions.beta_se_source}). Seed {r.seed}.
          {v.prob_negative > 0 && ` ${pct(v.prob_negative)} of runs give a negative equity value.`}
          {" "}Numerical check: {r.numerical_verification.verified ? "PASS" : "CHECK"} (engine vs single DCF error {r.numerical_verification.absolute_error.toExponential(2)}).
          {" "}{r.disclaimer} {r.scenario} scenario · retrieved {r.retrieved_at}.
        </p>
      </details>
    </>}
  </Panel>;
}
