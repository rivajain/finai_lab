// One AI analyst conversation for the whole app. The Equity "AI analyst" card and the copilot
// drawer are two views of it: same history, same running request. Clearing it deletes the
// history and cancels a request that is still running.
import { useSyncExternalStore } from "react";
import { getUi, notify, screenContextFor, setActiveSymbol } from "./store";

const API = (import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : "")).replace(/\/+$/, "");

export type Source = {
  number: number; title: string; filename?: string; source?: string; form?: string | null; filing_date?: string | null;
  where?: string | null; url?: string | null; link?: string | null; excerpt?: string; document_id?: string;
};
export type ChatMsg = {
  id: number; role: "user" | "assistant"; content: string; error?: boolean; stopped?: boolean;
  accuracy?: number; verification?: string; sources?: Source[]; page?: string; symbol?: string; uploadsInScope?: number; servedBy?: string;
};
type ChatState = { messages: ChatMsg[]; busy: boolean };

let state: ChatState = { messages: [], busy: false };
const listeners = new Set<() => void>();
let nextId = 1;
let controller: AbortController | null = null;
let generation = 0; // bumped by clear/stop so a late response is ignored
let defaultModel: Promise<string> | null = null;

function set(patch: Partial<ChatState>) {
  state = { ...state, ...patch };
  listeners.forEach(l => l());
}
const subscribe = (l: () => void) => { listeners.add(l); return () => listeners.delete(l); };
export const useChat = () => useSyncExternalStore(subscribe, () => state);
export const getChat = () => state;

// The model picked on AI Equity Research; the copilot uses the same one, like the shared conversation.
let preferredModel = "";
export const setPreferredModel = (m: string) => { preferredModel = m; };

function modelToUse(requested?: string) {
  if (requested || preferredModel) return Promise.resolve(requested || preferredModel);
  defaultModel ??= fetch(API + "/api/models").then(r => r.json()).then(d => d.default_model || "").catch(() => "");
  return defaultModel;
}

const PAGE_LABEL: Record<string, string> = {
  Dashboard: "Overview", Equity: "AI Equity Research", Valuation: "Valuation Workstation", Quant: "Quant Factor Lab",
  "M&A": "M&A Due Diligence", Bonds: "Bond Analytics", Reports: "Reports",
};
export const pageLabel = (p: string) => PAGE_LABEL[p] || p;

export async function sendChat(opts: { message: string; symbol?: string; model?: string; page: string }) {
  const message = opts.message.trim();
  if (!message || state.busy) return;
  const symbol = (opts.symbol || "").toUpperCase().trim() || undefined;
  const history = state.messages.filter(m => !m.error && !m.stopped).slice(-8).map(({ role, content }) => ({ role, content }));
  set({ messages: [...state.messages, { id: nextId++, role: "user", content: message, page: opts.page, symbol }], busy: true });
  const mine = ++generation;
  controller = new AbortController();
  const finish = (msg: Omit<ChatMsg, "id" | "role">) => {
    if (mine !== generation) return; // cleared or stopped meanwhile
    set({ messages: [...state.messages, { id: nextId++, role: "assistant", ...msg }], busy: false });
    controller = null;
  };
  const shouldNotify = () => { const ui = getUi(); return !ui.copilotOpen && ui.page !== "Equity"; };
  try {
    const model = await modelToUse(opts.model);
    if (!model) throw new Error("The AI model is not configured. Check the backend OpenRouter settings.");
    const r = await fetch(API + "/api/agent/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal: controller.signal,
      body: JSON.stringify({ agent: "equity", message, history, candidates: 1, top_k: 6, model, symbol,
        page: pageLabel(opts.page), page_context: screenContextFor(opts.page) || undefined }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Request failed");
    finish({ content: d.answer || "The model returned an empty answer.", accuracy: typeof d.accuracy_score === "number" ? d.accuracy_score : undefined, uploadsInScope: d.uploads_in_scope, servedBy: d.served_by || undefined,
      verification: d.verification_reason, sources: d.sources || [], symbol });
    if (mine !== generation) return;
    if (symbol) setActiveSymbol(symbol);
    if (shouldNotify()) notify({ title: "AI analyst answer ready", detail: message.length > 70 ? message.slice(0, 70) + "…" : message, page: "copilot", kind: "success" });
  } catch (e: any) {
    if (e?.name === "AbortError" || mine !== generation) return;
    finish({ content: e?.message || "Request failed", error: true });
    if (shouldNotify()) notify({ title: "AI analyst could not answer", detail: e?.message, kind: "error", page: "copilot" });
  }
}

/** Delete the conversation; a request still running is cancelled and its answer discarded. */
export function clearChat() {
  generation++;
  controller?.abort();
  controller = null;
  set({ messages: [], busy: false });
}

/** Cancel the running request but keep the conversation. */
export function stopChat() {
  if (!state.busy) return;
  generation++;
  controller?.abort();
  controller = null;
  set({ messages: [...state.messages, { id: nextId++, role: "assistant", content: "Stopped.", stopped: true }], busy: false });
}

/** Question/answer pairs with their sources, for the PDF report. */
export function conversationForReport() {
  const out: { question: string; answer: string; sources: Source[]; verification?: number; served_by?: string }[] = [];
  const m = state.messages;
  for (let i = 0; i < m.length; i++) {
    if (m[i].role !== "user") continue;
    const a = m[i + 1];
    if (a && a.role === "assistant" && !a.error && !a.stopped) out.push({ question: m[i].content, answer: a.content, sources: a.sources || [], verification: a.accuracy, served_by: a.servedBy });
  }
  return out;
}
