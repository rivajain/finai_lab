// Themed form controls. NumberField is a drop-in for <input type="number"> with − / + buttons in the
// app's style instead of the browser's light spinner arrows.
import React, { useRef, useState } from "react";
import { Building2, Minus, Plus, Search } from "lucide-react";
import { useSearch } from "./overview";

type Props = React.InputHTMLAttributes<HTMLInputElement>;

export function NumberField({ className, style, ...props }: Props) {
  const ref = useRef<HTMLInputElement>(null);
  const step = (dir: 1 | -1) => {
    const el = ref.current;
    if (!el || el.disabled || el.readOnly) return;
    // An empty field ("auto" placeholders) starts from min, or 0.
    if (el.value === "") el.value = String(el.min !== "" ? el.min : 0);
    else {
      try { dir > 0 ? el.stepUp() : el.stepDown(); }
      catch { el.value = String(Number(el.value) + dir * Number(el.step || 1)); }
    }
    // stepUp() bypasses React's value tracking, so a real input event makes onChange fire as if typed.
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.focus({ preventScroll: true });
  };
  const atMin = props.min != null && props.value !== "" && props.value != null && Number(props.value) <= Number(props.min);
  const atMax = props.max != null && props.value !== "" && props.value != null && Number(props.value) >= Number(props.max);
  return <span className={`num-field${props.disabled ? " disabled" : ""}`} style={style}>
    <input ref={ref} type="number" className={className} {...props} />
    <span className="num-steps">
      <button type="button" tabIndex={-1} aria-label="Decrease" disabled={props.disabled || atMin} onMouseDown={e => e.preventDefault()} onClick={() => step(-1)}><Minus size={12} /></button>
      <button type="button" tabIndex={-1} aria-label="Increase" disabled={props.disabled || atMax} onMouseDown={e => e.preventDefault()} onClick={() => step(1)}><Plus size={12} /></button>
    </span>
  </span>;
}

/** Company field for the Equity page: type a name or ticker, pick from the list, then press GO.
 *  Picking only fills the field; nothing loads until GO (or Enter on a filled field). */
export function CompanyPicker({ value, onChange, onGo, loading }: { value: string; onChange: (v: string) => void; onGo: (ticker: string) => void; loading: boolean }) {
  const [open, setOpen] = useState(false);
  const [hi, setHi] = useState(0);
  const [picked, setPicked] = useState<{ ticker: string; name: string } | null>(null);
  const found = useSearch(open ? value : "");
  const list = found.companies.slice(0, 7);
  const go = () => { const t = value.trim().toUpperCase(); if (!t || loading) return; setOpen(false); onGo(t); };
  const pick = (c: any) => { onChange(c.ticker); setPicked({ ticker: c.ticker, name: c.name }); setOpen(false); };
  const name = picked && picked.ticker === value.trim().toUpperCase() ? picked.name : "";
  return <div className="cp" onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget as any)) setOpen(false); }}>
    <div className="ticker-input-wrap cp-wrap"><Search size={14} />
      <input value={value} placeholder="Company or ticker, e.g. Apple or AAPL" aria-label="Company or ticker" role="combobox" aria-expanded={open && list.length > 0} aria-autocomplete="list"
        onChange={e => { onChange(e.target.value); setOpen(true); setHi(0); }}
        onFocus={() => value && setOpen(true)}
        onKeyDown={e => {
          if (e.key === "ArrowDown" && list.length) { e.preventDefault(); setOpen(true); setHi(h => Math.min(h + 1, list.length - 1)); }
          else if (e.key === "ArrowUp" && list.length) { e.preventDefault(); setHi(h => Math.max(h - 1, 0)); }
          else if (e.key === "Escape") setOpen(false);
          else if (e.key === "Enter") { e.preventDefault(); if (open && list[hi]) pick(list[hi]); else go(); }
        }} />
      {name && <span className="cp-name" title={name}>{name}</span>}
      <button className="ticker-go" onClick={go} disabled={loading || !value.trim()}>{loading ? "…" : "GO"}</button>
    </div>
    {open && list.length > 0 && <div className="ts-pop cp-pop" role="listbox">
      {list.map((c: any, i: number) => <button key={c.ticker} type="button" role="option" aria-selected={i === hi} className={i === hi ? "ts-item active" : "ts-item"}
        onMouseEnter={() => setHi(i)} onMouseDown={e => e.preventDefault()} onClick={() => pick(c)}>
        <span className="ts-icon"><Building2 size={14} /></span>
        <span className="ts-text"><span><span className="ts-ticker">{c.ticker}</span>{c.name}</span></span>
      </button>)}
      <div className="cp-hint">Pick a company, then press <b>GO</b></div>
    </div>}
  </div>;
}

/** What the Equity page shows before a company has been loaded. */
export function EquityStart({ loading, symbol, error }: { loading: boolean; symbol: string; error?: string }) {
  if (loading) return <div className="card eq-start"><span className="loading-spinner" /><div><b>Loading {symbol.toUpperCase()}…</b><p>Live price, SEC-reported financials and the latest filings.</p></div></div>;
  return <div className="card eq-start">
    <span className="eq-start-icon"><Search size={20} /></span>
    <div>
      {error && <div className="error-box">{error}</div>}
      <b>{error ? "Try another company" : "Choose a company to start"}</b>
      <p>Type a company name or ticker above, pick it from the list and press <b>GO</b>, or click one of the quick-select companies. Its price, financials, filings, valuation, forecast and ESG tabs fill in once it has loaded.</p>
    </div>
  </div>;
}
