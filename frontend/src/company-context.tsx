// The selected company, as a card in the sidebar: logo, listing, price, day change and market cap.
// Set when a company loads in AI Equity Research; Valuation and Quant pick its ticker up.
import { useState } from "react";
import { X } from "lucide-react";
import { setActiveCompany, useStore } from "./store";
import { fmtMoney, fmtPct, fmtPrice } from "./format";

const API = (import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : "")).replace(/\/+$/, "");

/** Yahoo's exchange names, shortened the way listings are usually written. */
export function exchangeLabel(x?: string) {
  if (!x) return "";
  if (/^nasdaq/i.test(x)) return "NASDAQ";
  if (/^nyse ?arca/i.test(x)) return "NYSE Arca";
  if (/^nyse ?american/i.test(x)) return "NYSE American";
  if (/^nyse/i.test(x)) return "NYSE";
  if (/^(otc|pnk|other otc)/i.test(x)) return "OTC";
  return x.toUpperCase();
}

const initials = (name: string, symbol: string) => {
  const words = name.replace(/\b(inc|corp|corporation|co|company|ltd|plc|group|holdings?|the)\b\.?/gi, "").trim().split(/\s+/).filter(Boolean);
  return (words.length >= 2 ? words[0][0] + words[1][0] : (words[0] || symbol).slice(0, 2)).toUpperCase();
};

/** Company logo on a light tile (logos are drawn for white backgrounds); initials when there is none. */
export function CompanyLogo({ symbol, name, size = 40 }: { symbol: string; name: string; size?: number }) {
  const [failed, setFailed] = useState<string | null>(null);
  const style = { width: size, height: size };
  if (failed === symbol) return <span className="co-logo co-logo-mono" style={style} aria-hidden>{initials(name, symbol)}</span>;
  return <span className="co-logo" style={style}>
    <img src={`${API}/api/logo/${encodeURIComponent(symbol)}`} alt={`${name} logo`} loading="lazy" onError={() => setFailed(symbol)} />
  </span>;
}

export function ActiveCompanyCard({ onOpen }: { onOpen: () => void }) {
  const c = useStore(s => s.company);
  if (!c) return null;
  const up = (c.changePct ?? 0) >= 0;
  return <div className="ctx-card">
    <button className="ctx-main" onClick={onOpen} title={`Open ${c.symbol} in AI Equity Research`}>
      <CompanyLogo symbol={c.symbol} name={c.name} />
      <span className="ctx-text">
        <b>{c.name}</b>
        <span className="ctx-line">{c.exchange ? `${exchangeLabel(c.exchange)}: ` : ""}{c.symbol}</span>
        {c.price != null && <span className="ctx-line ctx-price" title="Change since the previous close">{fmtPrice(c.price, c.currency)} {c.changePct != null && <em className={up ? "up" : "down"}>({fmtPct(c.changePct / 100, 2, true)})</em>}</span>}
        {c.marketCap != null && <span className="ctx-line">Market cap: {fmtMoney(c.marketCap, c.currency)}</span>}
      </span>
    </button>
    <button className="ctx-close" onClick={() => setActiveCompany(null)} aria-label={`Clear ${c.symbol}`} title="Clear the selected company"><X size={14} /></button>
    <div className="ctx-foot"><i />Active · used by Valuation &amp; Quant</div>
  </div>;
}
