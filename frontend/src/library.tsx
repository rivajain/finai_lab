// Library: your uploaded documents and every report you have generated, both kept on disk by the backend.
import React, { useEffect, useState, useSyncExternalStore } from "react";
import { AlertTriangle, Building2, Download, FileText, Globe2, Library as LibraryIcon, Trash2, Upload } from "lucide-react";
import { notify } from "./store";
import type { Source } from "./chat";

const API = (import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : "")).replace(/\/+$/, "");

export type UploadDoc = {
  document_id: string; filename: string; symbol: string | null; chunks: number; characters: number;
  uploaded_at?: string; indexed_at: string; size_bytes?: number; pages?: number | null; pages_with_text?: number | null; warnings?: string[];
};
export type SavedReport = { report_id: string; kind: "equity" | "esg" | "mna"; title: string; filename: string; symbols: string[]; created_at: string; size_bytes: number };

// ---------------------------------------------------------------- store

let state: { uploads: UploadDoc[]; reports: SavedReport[]; loaded: boolean; error: string } = { uploads: [], reports: [], loaded: false, error: "" };
const listeners = new Set<() => void>();
const set = (p: Partial<typeof state>) => { state = { ...state, ...p }; listeners.forEach(l => l()); };
export const useLibrary = () => useSyncExternalStore(l => { listeners.add(l); return () => listeners.delete(l); }, () => state);

export async function refreshLibrary() {
  try {
    const [d, r] = await Promise.all([fetch(API + "/api/documents").then(x => x.json()), fetch(API + "/api/reports").then(x => x.json())]);
    set({ uploads: (d.documents || []).filter((x: any) => x.source === "Upload"), reports: r.reports || [], loaded: true, error: "" });
  } catch { set({ loaded: true, error: "Could not reach the backend. Is it running on port 8000?" }); }
}

/** Upload files for one company (symbol) or for every company (blank). Notifies per file; returns what was indexed. */
export async function uploadFiles(files: File[], symbol: string, page: string): Promise<UploadDoc[]> {
  const done: UploadDoc[] = [];
  for (const f of files) {
    const fd = new FormData(); fd.append("file", f); fd.append("symbol", symbol.trim());
    try {
      const r = await fetch(API + "/api/documents/upload", { method: "POST", body: fd });
      const d = await r.json();
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Upload failed");
      done.push(d);
      const scope = d.symbol ? `searched for ${d.symbol} only` : "searched for every company";
      if (d.warnings?.length) notify({ title: `${d.filename} indexed, partly unreadable`, detail: d.warnings[0], kind: "info", page });
      else notify({ title: "Document indexed", detail: `${d.filename} · ${d.chunks} passages · ${scope}`, page });
    } catch (e: any) { notify({ title: `Could not index ${f.name}`, detail: e.message, kind: "error", page }); }
  }
  refreshLibrary();
  return done;
}

async function setScope(id: string, symbol: string) {
  const r = await fetch(`${API}/api/documents/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ symbol }) });
  if (!r.ok) notify({ title: "Could not change the company", detail: (await r.json().catch(() => ({}))).detail, kind: "error", page: "Reports" });
  refreshLibrary();
}

async function remove(kind: "documents" | "reports", id: string, name: string) {
  if (!confirm(`Delete ${name}? This cannot be undone.`)) return;
  const r = await fetch(`${API}/api/${kind}/${id}`, { method: "DELETE" });
  if (!r.ok) notify({ title: `Could not delete ${name}`, kind: "error", page: "Reports" });
  refreshLibrary();
}

// ---------------------------------------------------------------- "used your uploads" line

/** One line under an answer saying how much of the evidence came from the user's own documents. */
export function UploadUsage({ sources, inScope }: { sources?: Source[]; inScope?: number }) {
  if (inScope == null) return null;
  const used = (sources || []).filter(s => s.source === "Upload");
  if (!inScope) return null;
  const files = [...new Set(used.map(s => s.filename || s.title))];
  return <div className={`upload-usage${used.length ? "" : " none"}`}>
    <FileText size={12} />
    {used.length
      ? <span><b>{used.length} of {sources!.length}</b> passages came from your uploads ({files.join(", ")}); the rest from SEC filings.</span>
      : <span>None of your {inScope} upload{inScope > 1 ? "s" : ""} matched this question, so it was answered from SEC filings only.</span>}
  </div>;
}

// ---------------------------------------------------------------- page

const KIND: Record<SavedReport["kind"], [string, string]> = { equity: ["Equity research", "AI Equity Research"], esg: ["ESG", "AI Equity Research → ESG tab"], mna: ["M&A", "M&A Due Diligence"] };
const fmtSize = (b?: number) => b == null ? "" : b > 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`;
const fmtDate = (s?: string) => s ? new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "";

function ScopeEditor({ doc }: { doc: UploadDoc }) {
  const [v, setV] = useState(doc.symbol || "");
  useEffect(() => setV(doc.symbol || ""), [doc.symbol]);
  const save = () => { if (v.trim().toUpperCase() !== (doc.symbol || "")) setScope(doc.document_id, v); };
  return <label className={`lib-scope${doc.symbol ? "" : " all"}`} title="Which company's questions this document is searched for. Leave blank for every company.">
    {doc.symbol ? <Building2 size={12} /> : <Globe2 size={12} />}
    <input value={v} placeholder="All companies" maxLength={10} onChange={e => setV(e.target.value.toUpperCase())} onBlur={save} onKeyDown={e => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
  </label>;
}

export function ReportsLibrary({ Head }: { Head: any }) {
  const lib = useLibrary();
  const [ticker, setTicker] = useState("");
  const [busy, setBusy] = useState(false);
  const [kind, setKind] = useState<"all" | SavedReport["kind"]>("all");
  useEffect(() => { refreshLibrary(); }, []);
  const reports = lib.reports.filter(r => kind === "all" || r.kind === kind);

  async function onFiles(files: FileList | null) {
    if (!files?.length) return;
    setBusy(true); await uploadFiles(Array.from(files), ticker, "Reports"); setBusy(false);
  }

  return <>
    <Head eyebrow="WORKSPACE / LIBRARY" title="Reports & documents"
      description="Every report you have generated, ready to download again, and the documents you have added for the AI to read. Both are kept when the app restarts." />

    <div className="lib-how card">
      <div><b>How your documents are used</b>
        <p>Prices and financial statements always come live from Yahoo Finance and SEC filings. Your documents are <i>added</i> to the SEC filings the AI reads: for each question it picks the passages that match best from both, so a document is used only when it is relevant. Each answer says how many passages came from your uploads.</p></div>
    </div>

    <section className="card panel lib-section">
      <div className="lib-head"><div><h3><FileText size={16} /> Your documents <em>{lib.uploads.length}</em></h3>
        <span>Analyst notes, sustainability reports, broker research, earnings transcripts. PDF, TXT, MD or CSV.</span></div>
        <div className="lib-upload">
          <label className="lib-ticker" title="Tag the upload with a ticker so it is only searched for that company. Leave blank to use it for every company.">
            For<input value={ticker} placeholder="All companies" maxLength={10} onChange={e => setTicker(e.target.value.toUpperCase())} /></label>
          <label className="primary upload-btn"><Upload size={15} />{busy ? "Indexing…" : "Upload"}<input type="file" multiple accept=".pdf,.txt,.md,.csv" hidden onChange={e => { onFiles(e.target.files); e.target.value = ""; }} /></label>
        </div></div>
      {lib.error && <div className="error-box">{lib.error}</div>}
      {lib.loaded && !lib.uploads.length && !lib.error && <div className="lib-empty">No documents yet. Upload one here, or from the AI Equity Research or M&A pages.</div>}
      {lib.uploads.length > 0 && <div className="lib-table" role="table">
        <div className="lib-row lib-th" role="row"><span>Document</span><span>Searched for</span><span>Content</span><span>Added</span><span /></div>
        {lib.uploads.map(d => <div key={d.document_id} className="lib-row" role="row">
          <span className="lib-name"><FileText size={14} /><b title={d.filename}>{d.filename}</b>
            {d.warnings?.map(w => <small key={w} className="lib-warn"><AlertTriangle size={11} /> {w}</small>)}</span>
          <span><ScopeEditor doc={d} /></span>
          <span className="lib-muted">{d.pages ? `${d.pages_with_text}/${d.pages} pages readable · ` : ""}{d.chunks} passage{d.chunks === 1 ? "" : "s"}</span>
          <span className="lib-muted">{fmtDate(d.uploaded_at || d.indexed_at)}</span>
          <span className="lib-actions"><button className="icon-btn" title={`Delete ${d.filename}`} onClick={() => remove("documents", d.document_id, d.filename)}><Trash2 size={14} /></button></span>
        </div>)}
      </div>}
    </section>

    <section className="card panel lib-section">
      <div className="lib-head"><div><h3><LibraryIcon size={16} /> Generated reports <em>{lib.reports.length}</em></h3>
        <span>A copy of every PDF you download is saved here (the 100 most recent).</span></div>
        <div className="lib-filter" role="tablist">{(["all", "equity", "esg", "mna"] as const).map(k =>
          <button key={k} role="tab" aria-selected={kind === k} className={kind === k ? "active" : ""} onClick={() => setKind(k)}>
            {k === "all" ? "All" : KIND[k][0]} <small>{k === "all" ? lib.reports.length : lib.reports.filter(r => r.kind === k).length}</small></button>)}</div></div>
      {lib.loaded && !reports.length && !lib.error && <div className="lib-empty">
        {kind === "all" ? <>No reports yet. Generate one from <b>AI Equity Research</b> (Download report, or the ESG tab) or from <b>M&A Due Diligence</b>.</>
          : <>No {KIND[kind][0]} reports yet. Generate one from <b>{KIND[kind][1]}</b>.</>}</div>}
      {reports.length > 0 && <div className="lib-reports">{reports.map(r => <article key={r.report_id} className={`lib-report k-${r.kind}`}>
        <span className="lib-badge">{KIND[r.kind][0]}</span>
        <div><b>{r.title}</b><small>{fmtDate(r.created_at)} · {fmtSize(r.size_bytes)} · {r.filename}</small></div>
        <a className="secondary lib-dl" href={`${API}/api/reports/${r.report_id}`} download={r.filename}><Download size={14} /> Download</a>
        <button className="icon-btn" title={`Delete ${r.title}`} onClick={() => remove("reports", r.report_id, r.title)}><Trash2 size={14} /></button>
      </article>)}</div>}
    </section>
  </>;
}
