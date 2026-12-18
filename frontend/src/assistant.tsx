// Top-bar notification bell, the toast for a task that just finished, and the FinAI Copilot:
// a chat drawer that opens over any page, keeps its conversation while you move between pages,
// and knows which page and ticker you are on.
import React, { useEffect, useRef, useState } from "react";
import { Bell, CircleAlert, CircleCheck, Info, Maximize2, Minimize2, Send, Sparkles, Square, Trash2, X } from "lucide-react";
import { clearChat, pageLabel, sendChat, stopChat, useChat, type ChatMsg } from "./chat";
import { CitedMarkdown, SourceList } from "./cite";
import { UploadUsage } from "./library";
import { clearNotes, dismissToast, getUi, markAllRead, markRead, setCopilotOpen, useStore, useUi, type Note } from "./store";


function ago(t: number) {
  const s = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(t).toLocaleDateString();
}

const ICON = { success: CircleCheck, error: CircleAlert, info: Info };

function NoteIcon({ kind }: { kind: Note["kind"] }) {
  const I = ICON[kind];
  return <span className={`note-icon ${kind}`}><I size={15} /></span>;
}

// ---------------------------------------------------------------- bell

export function NotificationBell({ go }: { go: (page: string) => void }) {
  const notes = useStore(s => s.notes);
  const [open, setOpen] = useState(false);
  const [fresh, setFresh] = useState<Set<number>>(new Set()); // unread when the panel was opened
  const [, tick] = useState(0);
  const ref = useRef<HTMLDivElement>(null);
  const unread = notes.filter(n => !n.read).length;
  const [perm, setPerm] = useState(typeof Notification !== "undefined" ? Notification.permission : "denied");

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    const timer = setInterval(() => tick(n => n + 1), 30000); // keep "x min ago" fresh
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); clearInterval(timer); };
  }, [open]);

  return <div className="bell-wrap" ref={ref}>
    <button className={`icon-btn bell-btn${unread ? " has-unread" : ""}`} aria-label={unread ? `${unread} unread notifications` : "Notifications"} aria-expanded={open} title="Notifications" onClick={() => {
      if (!open) { setFresh(new Set(notes.filter(n => !n.read).map(n => n.id))); markAllRead(); }
      setOpen(!open); dismissToast();
    }}>
      <Bell />{unread > 0 && <span className="bell-badge" key={unread}>{unread > 9 ? "9+" : unread}</span>}
    </button>
    {open && <div className="note-panel" role="dialog" aria-label="Notifications">
      <div className="note-head">
        <b>Notifications</b>
        <div>
          {notes.length > 0 && <button onClick={clearNotes} title="Clear all"><Trash2 size={13} /></button>}
        </div>
      </div>
      {notes.length === 0
        ? <div className="note-empty"><Bell size={20} /><p>Nothing yet</p><span>When a simulation, valuation, ESG assessment, filing download, report or AI answer is ready, it appears here.</span></div>
        : <div className="note-list">{notes.map(n => <button key={n.id} className={`note-item${fresh.has(n.id) ? " unread" : ""}`} onClick={() => { markRead(n.id); if (n.page) go(n.page); setOpen(false); }}>
          <NoteIcon kind={n.kind} />
          <span className="note-text"><b>{n.title}</b>{n.detail && <span>{n.detail}</span>}<small>{ago(n.at)}{n.page ? " · open" : ""}</small></span>
        </button>)}</div>}
      {perm === "default" && <button className="note-desktop" onClick={() => Notification.requestPermission().then(setPerm)}>Also alert me when this tab is in the background</button>}
    </div>}
  </div>;
}

export function Toast({ go }: { go: (page: string) => void }) {
  const toast = useStore(s => s.toast);
  if (!toast) return null;
  return <div className={`toast ${toast.kind}`} role="status" key={toast.id}>
    <NoteIcon kind={toast.kind} />
    <button className="toast-body" onClick={() => { markRead(toast.id); if (toast.page) go(toast.page); dismissToast(); }}>
      <b>{toast.title}</b>{toast.detail && <span>{toast.detail}</span>}
    </button>
    <button className="toast-close" aria-label="Dismiss" onClick={dismissToast}><X size={14} /></button>
    <i className="toast-timer" />
  </div>;
}

// ---------------------------------------------------------------- chat (shared by the copilot and the Equity card)

const SUGGESTIONS: Record<string, string[]> = {
  Dashboard: ["What can this workspace do?", "Give me a quick overview of {T}'s business and valuation."],
  Equity: ["Give me an evidence-based overview of {T}: valuation drivers, outlook and key risks.", "Summarise {T}'s latest 10-K risk factors.", "What drove {T}'s revenue growth last year?"],
  Valuation: ["Explain the DCF result on this page in plain words.", "Which assumption moves {T}'s value the most?", "Is {T} cheap or expensive on these numbers?"],
  Quant: ["Explain the simulation results on this page.", "What does the max drawdown say about {T}'s risk?", "How should I read the percentile bands?"],
  "M&A": ["What should a financial due-diligence checklist cover?", "What are the main diligence risks for {T}?"],
  Bonds: ["Explain duration and convexity using this bond.", "How much does the price move if yields rise 1%?"],
  Reports: ["What should a good equity research report contain?", "Summarise the uploaded documents."],
};

function Message({ m }: { m: ChatMsg }) {
  return <div className={`chat-message ${m.role}${m.error ? " error" : ""}${m.stopped ? " stopped" : ""} cp-msg`}>
    <div className="chat-message-label">
      <span>{m.role === "user" ? `You${m.page ? ` · ${pageLabel(m.page)}` : ""}${m.symbol ? ` · ${m.symbol}` : ""}` : "FinAI Analyst"}</span>
      {m.role === "assistant" && !m.error && !m.stopped && (m.accuracy != null
        ? <span className={`accuracy-badge${m.accuracy < 60 ? " low" : ""}`} title={`A second model checked this answer against the filings and market data it was given and scored its support ${Math.round(m.accuracy)}/100.${m.verification ? " " + m.verification : ""}`}>Evidence check {Math.round(m.accuracy)}%</span>
        : m.verification && <span className="accuracy-badge unverified" title={m.verification}>Not verified</span>)}
      {m.servedBy && <span className="served-by" title="The model that wrote this answer">{m.servedBy.replace(/^(\w[\w ]*) · .*\/([^/:]+)(:free)?$/, "$2 · $1")}</span>}
    </div>
    {m.role === "assistant" && !m.error && !m.stopped
      ? <><CitedMarkdown text={m.content} sources={m.sources} /><UploadUsage sources={m.sources} inScope={m.uploadsInScope} /><SourceList text={m.content} sources={m.sources} /></>
      : <p>{m.content}</p>}
  </div>;
}

/** The conversation itself: messages, the thinking indicator with Stop, and starter questions. */
export function ChatThread({ page, symbol, onAsk }: { page: string; symbol: string; onAsk: (q: string) => void }) {
  const { messages, busy } = useChat();
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [messages.length, busy]);
  const ideas = (SUGGESTIONS[page] || SUGGESTIONS.Dashboard).map(x => x.replace("{T}", symbol || "the company"));
  return <div className="cp-thread" aria-live="polite">
    {messages.length === 0 && <div className="cp-welcome">
      <Sparkles size={22} />
      <p>Ask about anything in the app.</p>
      <span>Answers use live market data, {symbol || "the company"}'s SEC filings, your uploads and the results on this page — with links to the exact passages.</span>
      <div className="cp-ideas">{ideas.map(x => <button key={x} onClick={() => onAsk(x)} disabled={busy}>{x}</button>)}</div>
    </div>}
    {messages.map(m => <Message key={m.id} m={m} />)}
    {busy && <div className="chat-message assistant cp-msg"><div className="generating-message">
      <span className="loading-spinner" />Reading the evidence and writing an answer…
      <button className="cp-stop" onClick={stopChat}><Square size={10} /> Stop</button>
    </div></div>}
    <div ref={end} />
  </div>;
}

export function Composer({ onSend, placeholder, autoFocus }: { onSend: (q: string) => void; placeholder: string; autoFocus?: boolean }) {
  const { busy } = useChat();
  const [q, setQ] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { if (autoFocus) setTimeout(() => input.current?.focus(), 250); }, [autoFocus]);
  const send = () => { if (!q.trim() || busy) return; onSend(q); setQ(""); };
  return <form className="cp-ask" onSubmit={e => { e.preventDefault(); send(); }}>
    <textarea ref={input} rows={2} value={q} placeholder={placeholder} aria-label="Ask the AI analyst" onChange={e => setQ(e.target.value)}
      onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
    {busy ? <button type="button" className="cp-stop-btn" onClick={stopChat} aria-label="Stop"><Square size={14} /></button>
      : <button type="submit" disabled={!q.trim()} aria-label="Send"><Send size={16} /></button>}
  </form>;
}

/** Delete the conversation everywhere; asks first, and cancels a running answer. */
export function ClearChatButton() {
  const { messages, busy } = useChat();
  if (!messages.length && !busy) return null;
  return <button title="Delete this conversation (everywhere)" aria-label="Delete conversation" onClick={() => {
    if (window.confirm(busy ? "Delete the conversation and stop the answer being written?" : "Delete this conversation? It is shared by the AI analyst panel and the copilot.")) clearChat();
  }}><Trash2 size={15} /></button>;
}

/** The AI analyst card on the Equity page: same conversation as the copilot; expand opens the copilot. */
export function AnalystChat({ symbol, model, name }: { symbol: string; model: string; name?: string }) {
  return <div className="analyst-chat">
    <ChatThread page="Equity" symbol={symbol} onAsk={q => sendChat({ message: q, symbol, model, page: "Equity" })} />
    <Composer onSend={q => sendChat({ message: q, symbol, model, page: "Equity" })} placeholder={`Ask about ${name || symbol || "the company"}: valuation, risks, margins…`} />
  </div>;
}

export function AnalystActions() {
  return <div className="cp-actions analyst-actions">
    <ClearChatButton />
    <button title="Open in the side panel" aria-label="Open in the side panel" onClick={() => setCopilotOpen(true)}><Maximize2 size={15} /></button>
  </div>;
}

export function Copilot({ page }: { page: string }) {
  const { copilotOpen: open } = useUi();
  const active = useStore(s => s.activeSymbol);
  const [symbol, setSymbol] = useState(active);
  const [pinned, setPinned] = useState(false);       // user typed their own ticker
  const [wide, setWide] = useState(false);
  useEffect(() => { if (!pinned) setSymbol(active); }, [active, pinned]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === "Escape" && getUi().copilotOpen) setCopilotOpen(false); };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, []);
  const ask = (q: string) => sendChat({ message: q, symbol, page });

  return <aside className={`copilot-drawer${open ? " open" : ""}${wide ? " wide" : ""}`} aria-hidden={!open} aria-label="FinAI Copilot">
    <div className="cp-head">
      <b><Sparkles size={16} /> FinAI Analyst</b>
      <div className="cp-actions">
        <ClearChatButton />
        <button onClick={() => setWide(w => !w)} title={wide ? "Narrow" : "Widen"}>{wide ? <Minimize2 size={15} /> : <Maximize2 size={15} />}</button>
        <button onClick={() => setCopilotOpen(false)} title="Close (Esc) — the conversation is kept"><X size={16} /></button>
      </div>
    </div>
    <div className="cp-context">
      <span>On <b>{pageLabel(page)}</b></span>
      <label>Ticker<input value={symbol} onChange={e => { setSymbol(e.target.value.toUpperCase()); setPinned(true); }} placeholder="none" /></label>
      {pinned && symbol !== active && <button onClick={() => setPinned(false)} title="Follow the ticker you are working on">Follow {active}</button>}
      <span className="cp-shared">Same conversation as the Equity AI analyst</span>
    </div>
    <div className="cp-body"><ChatThread page={page} symbol={symbol} onAsk={ask} /></div>
    <Composer onSend={ask} placeholder={`Ask about ${symbol || "anything"}…  (Enter to send, Shift+Enter for a new line)`} autoFocus={open} />
  </aside>;
}
