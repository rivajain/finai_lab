// Markdown with live citations. "[SOURCE 3]" in an AI answer becomes a chip naming the document;
// hovering shows the exact filing, date, passage and quote, and clicking opens the filing at
// that passage. Each answer lists its sources underneath.
import React, { useMemo, useState } from "react";
import { createPortal } from "react-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Source } from "./chat";

// [SOURCE 1], [SOURCE 1, 6], [Source 1, SOURCE 5], (Sources 2 and 3), (Source 9–11), [deal model].
// The backend already normalises answers to [SOURCE n] / [DEAL MODEL]; this also covers older ones.
const CITE = /[[(]\s*(?:(?:sources?\s*\d+(?:\s*[-–—]\s*\d+)?|\d+(?:\s*[-–—]\s*\d+)?|deal\s*model)\s*(?:,|;|&|and)?\s*)+[\])]/gi;
const isCite = (m: string) => /source|deal\s*model/i.test(m);

function expand(m: string) {
  const out: string[] = [];
  for (const it of m.matchAll(/(\d+)(?:\s*[-–—]\s*(\d+))?|deal\s*model/gi)) {
    if (!it[1]) { out.push("[Deal model](#deal-model)"); continue; }
    const a = Number(it[1]), b = Number(it[2] || it[1]);
    for (let k = a; k <= (b >= a && b - a <= 12 ? b : a); k++) out.push(`[${k}](#cite-${k})`);
  }
  return [...new Set(out)].join("");
}

function linkCitations(text: string) {
  return text
    .replace(/[\u202f\u2009\u00a0]/g, " ")
    .replace(/<br\s*\/?>/gi, " ") // models sometimes put <br> in table cells
    .replace(/\s*[(（]\s*((?:\[(?:SOURCE \d+|DEAL MODEL)\][\s,;&]*(?:and\s*)?)+)[)）]/gi, (_m, inner) => " " + inner.replace(/[^\]]*?(\[[^\]]+\])/g, "$1"))
    .replace(CITE, m => isCite(m) ? expand(m) : m);
}

export function citedNumbers(text: string) {
  const seen = new Set<number>();
  for (const m of linkCitations(text).matchAll(/#cite-(\d+)/g)) seen.add(Number(m[1]));
  return seen;
}

const shortForm = (s?: Source) => s ? (s.form || (s.source === "Upload" ? "Upload" : "Doc")) : "?";
const fmtDate = (d?: string | null) => d ? new Date(d + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : null;
const metaLine = (s: Source) => [fmtDate(s.filing_date) && `filed ${fmtDate(s.filing_date)}`, s.where, s.source].filter(Boolean).join(" · ");

function CiteChip({ n, src }: { n: number; src?: Source }) {
  const [box, setBox] = useState<DOMRect | null>(null);
  const href = src?.link || src?.url || undefined;
  const pop = box && src && createPortal(
    <div className="cite-pop" role="tooltip" style={{ left: Math.min(box.left, window.innerWidth - 340), top: box.bottom + 8 > window.innerHeight - 180 ? box.top - 8 : box.bottom + 8, transform: box.bottom + 8 > window.innerHeight - 180 ? "translateY(-100%)" : undefined }}>
      <b>[{n}] {src.title}</b>
      <span>{metaLine(src)}</span>
      {src.excerpt && <q>{src.excerpt.slice(0, 260)}{src.excerpt.length > 260 ? "…" : ""}</q>}
      {href && <small>Click to open the filing at this passage</small>}
    </div>, document.body);
  const chip = <>
    <span className="cite-n">{n}</span>{src && <span className="cite-form">{shortForm(src)}</span>}
  </>;
  const common = { className: `cite-chip${src ? "" : " missing"}`, onMouseEnter: (e: React.MouseEvent) => setBox((e.currentTarget as HTMLElement).getBoundingClientRect()), onMouseLeave: () => setBox(null),
    "aria-label": src ? `Source ${n}: ${src.title}, ${metaLine(src)}` : `Source ${n} (not in the retrieved passages)` };
  return <>{href ? <a {...common} href={href} target="_blank" rel="noreferrer">{chip}</a> : <span {...common}>{chip}</span>}{pop}</>;
}

export function CitedMarkdown({ text, sources }: { text: string; sources?: Source[] }) {
  const byNumber = useMemo(() => new Map((sources || []).map((s, i) => [s.number ?? i + 1, s])), [sources]);
  return <div className="markdown-content">
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={{
      a: ({ href, children }) => {
        const m = href?.match(/^#cite-(\d+)$/);
        if (m) return <CiteChip n={Number(m[1])} src={byNumber.get(Number(m[1]))} />;
        if (href === "#deal-model") return <span className="cite-chip cite-model" title="Figure from the deal analysis on this page, not from a filing">Deal model</span>;
        return <a href={href} target="_blank" rel="noreferrer">{children}</a>;
      },
      table: ({ children }) => <div className="md-table"><table>{children}</table></div>,
    }}>{linkCitations(text)}</ReactMarkdown>
  </div>;
}

/** The documents behind an answer: cited ones first, the rest of the retrieved passages folded away. */
export function SourceList({ text, sources }: { text: string; sources?: Source[] }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!sources?.length) return null;
  const cited = citedNumbers(text);
  const used = sources.filter(s => cited.has(s.number));
  const rest = sources.filter(s => !cited.has(s.number));
  const row = (s: Source) => <li key={s.number} className={open === s.number ? "open" : ""}>
    <button className="src-row" onClick={() => setOpen(open === s.number ? null : s.number)} aria-expanded={open === s.number}>
      <span className="cite-n">{s.number}</span>
      <span className="src-text"><b>{s.title}</b><small>{metaLine(s)}</small></span>
    </button>
    {(s.link || s.url) && <a className="src-open" href={s.link || s.url || undefined} target="_blank" rel="noreferrer">Open passage ↗</a>}
    {open === s.number && s.excerpt && <q className="src-quote">{s.excerpt}</q>}
  </li>;
  return <div className="src-list">
    <div className="src-head">Sources {used.length ? `· ${used.length} cited` : "· none cited by number"}</div>
    {used.length > 0 && <ol>{used.map(row)}</ol>}
    {rest.length > 0 && <details className="src-more"><summary>{rest.length} more passage{rest.length > 1 ? "s" : ""} retrieved but not cited</summary><ol>{rest.map(row)}</ol></details>}
  </div>;
}
