// The company the open tab is about, as a card in the sidebar: logo, listing, price, day change and market cap.
// Each tab sets its own when its results load (M&A sets two: acquirer and target), so switching tabs switches the card.
import { useEffect, useState, type ReactNode } from "react";
import { X } from "lucide-react";
import { pageCompanies, requestOpen, setPageCompanies, useStore, type ActiveCompany } from "./store";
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

/** Card details a page didn't pass (price, listing, market cap), from /api/quote; one request per ticker a minute. */
type Quote = { name?: string; exchange?: string; currency?: string; price?: number | null; change_percent?: number | null; market_cap?: number | null };
const quotes = new Map<string, { at: number; p: Promise<Quote | null> }>();
function loadQuote(symbol: string) {
  const hit = quotes.get(symbol);
  if (hit && Date.now() - hit.at < 60_000) return hit.p;
  const p = fetch(`${API}/api/quote/${encodeURIComponent(symbol)}`).then(r => (r.ok ? r.json() : null)).catch(() => null);
  quotes.set(symbol, { at: Date.now(), p });
  return p;
}
function useFilled(c: ActiveCompany): ActiveCompany {
  const complete = c.price != null && !!c.exchange && c.marketCap != null && !!c.name;
  const [q, setQ] = useState<{ symbol: string; quote: Quote } | null>(null);
  useEffect(() => {
    if (complete) return;
    let live = true;
    loadQuote(c.symbol).then(quote => { if (live && quote) setQ({ symbol: c.symbol, quote }); });
    return () => { live = false; };
  }, [c.symbol, complete]);
  const f = q?.symbol === c.symbol ? q.quote : {};
  return { ...c, name: c.name || f.name || c.symbol, exchange: c.exchange || f.exchange, currency: c.currency || f.currency,
    price: c.price ?? f.price, changePct: c.changePct ?? f.change_percent, marketCap: c.marketCap ?? f.market_cap };
}

const PAGE_LABELS: Record<string, string> = { Equity: "AI Equity Research", Valuation: "Valuation Workstation", Quant: "Quant Factor Lab", "M&A": "M&A Due Diligence" };
const listing = (c: ActiveCompany) => `${c.exchange ? `${exchangeLabel(c.exchange)}: ` : ""}${c.symbol}`;
const change = (c: ActiveCompany) => c.changePct != null && <em className={c.changePct >= 0 ? "up" : "down"}>({fmtPct(c.changePct / 100, 2, true)})</em>;

/** Clicking a card opens that company in AI Equity Research (except on that page itself). */
function Open({ c, page, className, children }: { c: ActiveCompany; page: string; className: string; children: ReactNode }) {
  if (page === "Equity") return <div className={className}>{children}</div>;
  return <button className={className} onClick={() => requestOpen("Equity", { symbol: c.symbol })} title={`Open ${c.symbol} in AI Equity Research`}>{children}</button>;
}

function Wide({ c: given, page }: { c: ActiveCompany; page: string }) {
  const c = useFilled(given);
  return <Open c={c} page={page} className="ctx-main">
    <CompanyLogo symbol={c.symbol} name={c.name!} />
    <span className="ctx-text">
      <b>{c.name}</b>
      <span className="ctx-line">{listing(c)}</span>
      {c.price != null && <span className="ctx-line ctx-price" title="Change since the previous close">{fmtPrice(c.price, c.currency)} {change(c)}</span>}
      {c.marketCap != null && <span className="ctx-line">Market cap: {fmtMoney(c.marketCap, c.currency)}</span>}
    </span>
  </Open>;
}

/** "Microsoft Corporation" → "Microsoft": the square tiles have room for one short line. */
const shortName = (n: string) => n.replace(/[,.]?\s+(inc|corp|corporation|co|company|ltd|limited|plc|holdings?|group|n\.?v|s\.?a|ag|se)\.?$/i, "").replace(/[,.]?\s+(inc|corp|corporation|co|company|ltd|limited|plc|holdings?|group)\.?$/i, "").trim() || n;

function Square({ c: given, page }: { c: ActiveCompany; page: string }) {
  const c = useFilled(given);
  return <Open c={c} page={page} className="ctx-square">
    <span className="ctx-sq-top"><CompanyLogo symbol={c.symbol} name={c.name!} size={26} />{c.role && <small>{c.role}</small>}</span>
    <b title={c.name}>{shortName(c.name!)}</b>
    <span className="ctx-line">{listing(c)}</span>
    {c.price != null && <span className="ctx-line ctx-price" title="Change since the previous close">{fmtPrice(c.price, c.currency)} {c.changePct != null && <em className={c.changePct >= 0 ? "up" : "down"}>{fmtPct(c.changePct / 100, 2, true)}</em>}</span>}
    {c.marketCap != null && <span className="ctx-line">Cap {fmtMoney(c.marketCap, c.currency)}</span>}
  </Open>;
}

/** The sidebar card for the page that is open: the company (or, in M&A, the two companies) its results are about. */
export function ActiveCompanyCard({ page }: { page: string }) {
  const list = useStore(s => pageCompanies(s, page));
  if (!list.length) return null;
  const clear = <button className="ctx-close" onClick={() => setPageCompanies(page, null)} aria-label={`Clear ${list.map(c => c.symbol).join(" and ")}`} title="Clear this tab's company and results"><X size={14} /></button>;
  const foot = <div className="ctx-foot"><i />Active in {PAGE_LABELS[page] || page}</div>;
  if (list.length === 1) return <div className="ctx-card">
    <Wide c={list[0]} page={page} />{clear}{foot}
  </div>;
  return <div className="ctx-card ctx-pair">
    <div className="ctx-squares">{list.slice(0, 2).map(c => <Square key={c.symbol + (c.role || "")} c={c} page={page} />)}</div>
    {clear}{foot}
  </div>;
}
