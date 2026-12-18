// "Lively" chart and number pieces shared by every page, in the style of Quant Factor Lab:
// lines draw themselves in sequence, the newest point pulses, a crosshair follows the pointer,
// hovered points grow, and headline numbers count up. All of it respects prefers-reduced-motion.
import React, { useEffect, useRef, useState } from "react";

export const ACCENT = "#f43f5e";
export const MUTED = "#8b95a7";

export const reduceMotion = () =>
  typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/**
 * True once the element has been at least `threshold` visible. It stays true, so an animation
 * plays the first time the user scrolls to it (or opens the page it is on) and not again.
 */
export function useInView<T extends Element>(threshold = 0.25): [React.RefObject<T | null>, boolean] {
  const ref = useRef<T | null>(null);
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    if (seen) return;
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") { setSeen(true); return; }
    const io = new IntersectionObserver(entries => {
      if (entries.some(e => e.isIntersecting && e.intersectionRatio >= threshold)) { setSeen(true); io.disconnect(); }
    }, { threshold: [0, threshold, 1] });
    io.observe(el);
    return () => io.disconnect();
  }, [seen, threshold]);
  return [ref, seen];
}

/** Mounts a chart only when it scrolls into view, so its drawing animation starts where the user can see it. */
export function InView({ children, threshold = 0.25 }: { children: React.ReactNode; threshold?: number }) {
  const [ref, seen] = useInView<HTMLDivElement>(threshold);
  return <div ref={ref} className="in-view">{seen ? children : null}</div>;
}

export const DRAW_MS = 1500;     // one line drawing itself
export const STAGGER_MS = 350;   // gap before the next series starts

/** Recharts animation props for the i-th series: each one starts drawing after the previous. */
export function draw(i = 0, extraDelay = 0) {
  const off = reduceMotion();
  return {
    isAnimationActive: !off,
    animationBegin: off ? 0 : extraDelay + i * STAGGER_MS,
    animationDuration: DRAW_MS,
    animationEasing: "ease-out" as const,
  };
}

/** Time at which series i has finished drawing (for the pulse dot to appear). */
export const drawnAt = (i = 0, extraDelay = 0) => (reduceMotion() ? 0 : extraDelay + i * STAGGER_MS + DRAW_MS);

export const CURSOR = { stroke: MUTED, strokeWidth: 1, strokeDasharray: "4 4" };
export const activeDot = (color = ACCENT) => ({ r: 6, fill: color, stroke: "#0b0b0b", strokeWidth: 2 });
export const TOOLTIP = {
  contentStyle: { background: "#0b0b0b", border: "1px solid #333", borderRadius: 8, color: "#fff", fontSize: 12, boxShadow: "0 8px 24px #0008" },
  labelStyle: { color: "#b9c2d0", marginBottom: 4 },
  cursor: CURSOR,
  animationDuration: 150,
};

/**
 * A Recharts `dot` renderer that draws nothing except a pulsing marker on the last point
 * that has a value, shown once the line has finished drawing.
 */
export function pulseDot(lastIndex: number, color = ACCENT, delayMs = DRAW_MS) {
  return (props: any) => {
    const { cx, cy, index } = props;
    if (index !== lastIndex || cx == null || cy == null || !Number.isFinite(cx) || !Number.isFinite(cy)) return <g key={`d${index}`} />;
    return <g key={`d${index}`} className="live-pulse" style={{ animationDelay: `${delayMs}ms` }}>
      <circle cx={cx} cy={cy} r={4} fill={color} />
      <circle cx={cx} cy={cy} r={4} fill="none" stroke={color} strokeWidth={2} className="live-pulse-ring" style={{ animationDelay: `${delayMs}ms` }} />
    </g>;
  };
}

/** Index of the last row where `key` holds a finite number. */
export function lastIndexOf(data: any[], key: string) {
  for (let i = data.length - 1; i >= 0; i--) if (Number.isFinite(Number(data[i]?.[key])) && data[i]?.[key] != null) return i;
  return -1;
}

/** Changes whenever the data really changes, so charts can be re-keyed and redraw from scratch. */
export function dataKey(data: any[] | undefined, ...keys: string[]) {
  if (!data?.length) return "empty";
  const a = data[0], b = data[data.length - 1];
  return [data.length, ...keys.flatMap(k => [a?.[k], b?.[k]])].join("|");
}

// ---------------------------------------------------------------- count-up numbers

// Thousands groups must be exact ("1,234,567"); a decimal comma such as "4,75" is not animated.
const NUM = /-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?/;
const AMBIGUOUS = (s: string, m: string) => /\d,\d/.test(s) && !/^-?\d{1,3}(?:,\d{3})+(?:\.\d+)?$/.test(m);

/**
 * Counts the first number in `value` up from zero (or from its previous value) while keeping
 * the surrounding text, the decimals and the thousands separators: "$326.57", "-36.4%", "14.53B".
 */
export function CountUp({ value, ms = 900 }: { value: React.ReactNode; ms?: number }) {
  const text = typeof value === "string" || typeof value === "number" ? String(value) : null;
  const raw = text ? text.match(NUM) : null;
  const match = raw && text && !AMBIGUOUS(text, raw[0]) ? raw : null;
  const target = match ? Number(match[0].replace(/,/g, "")) : NaN;
  const decimals = match && match[0].includes(".") ? match[0].split(".")[1].length : 0;
  const grouped = !!match && match[0].includes(",");
  const from = useRef(0);   // where the next count starts: the last number shown, or 0
  const [ref, seen] = useInView<HTMLSpanElement>(0.5);
  const [shown, setShown] = useState(0);

  useEffect(() => {
    if (!Number.isFinite(target)) { from.current = 0; return; }
    if (!seen) return; // hold at 0 until the number is on screen
    if (reduceMotion()) { setShown(target); from.current = target; return; }
    const start = performance.now(), a = from.current, b = target;
    let frame = 0;
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / ms), eased = 1 - Math.pow(1 - t, 3);
      setShown(a + (b - a) * eased);
      if (t < 1) frame = requestAnimationFrame(tick); else from.current = b;
    };
    frame = requestAnimationFrame(tick);
    return () => { cancelAnimationFrame(frame); from.current = b; };
  }, [target, ms, seen]);

  if (!text || !match || !Number.isFinite(target)) return <span ref={ref} className="count-up">{value}</span>;
  const num = grouped
    ? shown.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
    : shown.toFixed(decimals);
  return <span ref={ref} className="count-up">{text.slice(0, match.index)}{num}{text.slice((match.index || 0) + match[0].length)}</span>;
}
