// One way to show numbers everywhere: 478834000000 → "$478.83B", -2300000 → "−$2.3M", 1250 → "$1.25K".
// Prices and per-share amounts keep cents ("$350.37"); percentages carry an explicit sign when asked.
const MINUS = "−";
const symbols = new Map<string, string>();

export function currencySymbol(currency?: string | null): string {
  const cur = (currency || "USD").toUpperCase();
  if (!symbols.has(cur)) {
    let sym = cur + " ";
    try {
      sym = new Intl.NumberFormat("en-US", { style: "currency", currency: cur, currencyDisplay: "narrowSymbol" })
        .formatToParts(0).find(p => p.type === "currency")?.value || sym;
    } catch { /* unknown code: show it as text */ }
    symbols.set(cur, sym);
  }
  return symbols.get(cur)!;
}

const num = (v: any) => (v == null || v === "" || !Number.isFinite(Number(v)) ? null : Number(v));
const UNITS: [number, string][] = [[1e12, "T"], [1e9, "B"], [1e6, "M"], [1e3, "K"]];

/** 1234567 → "1.23M"; below 1,000 the number is shown with up to `decimals` places. No sign handling. */
function abbreviate(a: number, decimals: number, small: number) {
  for (const [size, unit] of UNITS) {
    if (a >= size * 0.9995) {
      const n = a / size;
      // 999.996M would round to "1000.00M": move up a unit instead
      if (unit !== "T" && Number(n.toFixed(decimals)) >= 1000) continue;
      return `${n.toFixed(decimals)}${unit}`;
    }
  }
  return a.toLocaleString("en-US", { minimumFractionDigits: small, maximumFractionDigits: small });
}

type Opts = { decimals?: number; signed?: boolean; empty?: string };

/** Money with K/M/B/T: fmtMoney(478834000000) → "$478.83B"; negative → "−$2.30M"; signed → "+$1.20B". */
export function fmtMoney(v: any, currency?: string | null, o: Opts = {}) {
  const x = num(v);
  if (x == null) return o.empty ?? "—";
  const a = Math.abs(x), sign = x < 0 ? MINUS : o.signed && x > 0 ? "+" : "";
  return `${sign}${currencySymbol(currency)}${abbreviate(a, o.decimals ?? 2, o.decimals ?? 2)}`;
}

/** Share prices and per-share amounts, always with cents: "$1,234.56", "−$0.45". */
export function fmtPrice(v: any, currency?: string | null, o: Opts = {}) {
  const x = num(v);
  if (x == null) return o.empty ?? "—";
  const a = Math.abs(x), sign = x < 0 ? MINUS : o.signed && x > 0 ? "+" : "";
  const d = o.decimals ?? 2;
  return `${sign}${currencySymbol(currency)}${a.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d })}`;
}

/** Counts (shares, volume): "15.12B", "38.4K", "950". */
export function fmtCount(v: any, o: Opts = {}) {
  const x = num(v);
  if (x == null) return o.empty ?? "—";
  const sign = x < 0 ? MINUS : o.signed && x > 0 ? "+" : "";
  return sign + abbreviate(Math.abs(x), o.decimals ?? 2, 0);
}

/** A fraction as a percentage: fmtPct(0.1234) → "12.3%"; signed → "+12.3%" / "−4.0%". */
export function fmtPct(v: any, decimals = 1, signed = false, empty = "—") {
  const x = num(v);
  if (x == null) return empty;
  const sign = x < 0 ? MINUS : signed && x > 0 ? "+" : "";
  return `${sign}${Math.abs(x * 100).toFixed(decimals)}%`;
}

/** Axis ticks: short, without a needless ".0" ("$400B", "$1.5T", "−$20M"). */
export const tickMoney = (currency?: string | null) => (v: any) =>
  Math.abs(Number(v)) < 1000 ? fmtMoney(v, currency, { decimals: 0 }) : fmtMoney(v, currency, { decimals: 1 }).replace(/\.0(?=[KMBT])/, "");
