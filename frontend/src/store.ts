// Tiny app-wide store, no library needed: notifications for finished tasks; the company each page is
// showing (for the sidebar card) and the ticker last worked on, so the copilot follows the user;
// each page's on-screen results, sent with copilot questions; and UI state such as open requests.
import { useSyncExternalStore } from "react";

export type NoteKind = "success" | "error" | "info";
export type Note = {
  id: number;
  title: string;
  detail?: string;
  kind: NoteKind;
  page?: string;        // page to open when the notification is clicked
  at: number;
  read: boolean;
};

/** A company a page is showing, for the sidebar card. Fields left out are looked up by the card. */
export type ActiveCompany = { symbol: string; name?: string; role?: string; exchange?: string; price?: number | null; changePct?: number | null; marketCap?: number | null; currency?: string };

/** companies: per page, the companies its results are about (M&A has two). Pages stay mounted, so each keeps its own. */
type State = { notes: Note[]; activeSymbol: string; companies: Record<string, ActiveCompany[]>; toast: Note | null; screen: Record<string, string> };

let state: State = { notes: [], activeSymbol: "AAPL", companies: {}, toast: null, screen: {} };
const listeners = new Set<() => void>();
let nextId = 1;
let toastTimer: ReturnType<typeof setTimeout> | undefined;
const MAX_NOTES = 50;

function set(patch: Partial<State>) {
  state = { ...state, ...patch };
  listeners.forEach(l => l());
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

export function useStore<T>(select: (s: State) => T): T {
  return useSyncExternalStore(subscribe, () => select(state));
}

/** Record a finished task. Shows a toast, adds to the bell, and a desktop alert when the tab is hidden. */
export function notify(n: { title: string; detail?: string; kind?: NoteKind; page?: string }) {
  const note: Note = { id: nextId++, kind: "success", ...n, at: Date.now(), read: false };
  set({ notes: [note, ...state.notes].slice(0, MAX_NOTES), toast: note });
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => set({ toast: null }), 5000);
  if (typeof document !== "undefined" && document.hidden && typeof Notification !== "undefined" && Notification.permission === "granted") {
    try { new Notification(`FinAI · ${note.title}`, { body: note.detail || "" }); } catch { /* some browsers block constructor */ }
  }
}

export const dismissToast = () => set({ toast: null });
export const markAllRead = () => set({ notes: state.notes.map(n => ({ ...n, read: true })) });
export const markRead = (id: number) => set({ notes: state.notes.map(n => (n.id === id ? { ...n, read: true } : n)) });
export const clearNotes = () => set({ notes: [] });

export function setActiveSymbol(symbol: string | undefined | null) {
  const s = (symbol || "").toUpperCase().trim();
  if (s && s !== state.activeSymbol) set({ activeSymbol: s });
}

/** Set (or with null, clear) the companies a page is showing. The last one also becomes the copilot's ticker. */
export function setPageCompanies(page: string, list: ActiveCompany[] | null) {
  const companies = { ...state.companies };
  if (list?.length) companies[page] = list.map(c => ({ ...c, symbol: c.symbol.toUpperCase().trim() }));
  else delete companies[page];
  set(list?.length ? { companies, activeSymbol: companies[page][companies[page].length - 1].symbol } : { companies });
}
/** The companies a page is showing; a stable empty list when none, so selectors don't re-render. */
const NONE: ActiveCompany[] = [];
export const pageCompanies = (s: State, page: string) => s.companies[page] || NONE;

/**
 * Short text summary of the results a page is showing, keyed by page and section. The copilot
 * sends the summaries for the current page with each question so it can explain them.
 */
export function setScreenContext(page: string, section: string, summary: string) {
  set({ screen: { ...state.screen, [`${page}::${section}`]: summary } });
}
export function screenContextFor(page: string) {
  return Object.entries(state.screen)
    .filter(([k]) => k.startsWith(`${page}::`))
    .map(([k, v]) => `[${k.split("::")[1]}] ${v}`)
    .join("\n");
}

// ---------------------------------------------------------------- UI state shared outside React trees

/** A request from search or the Overview to open a page, optionally with a ticker and an Equity tab. */
export type OpenRequest = { page: string; symbol?: string; tab?: string; n: number };
type Ui = { copilotOpen: boolean; page: string; open: OpenRequest | null };
let ui: Ui = { copilotOpen: false, page: "Dashboard", open: null };
const uiListeners = new Set<() => void>();
const setUi = (patch: Partial<Ui>) => { ui = { ...ui, ...patch }; uiListeners.forEach(l => l()); };
export const getUi = () => ui;
export const useUi = () => useSyncExternalStore(l => { uiListeners.add(l); return () => uiListeners.delete(l); }, () => ui);
export const setCopilotOpen = (open: boolean) => setUi({ copilotOpen: open });
export const toggleCopilot = () => setUi({ copilotOpen: !ui.copilotOpen });
export const setCurrentPage = (page: string) => setUi({ page });
let openCount = 0;
export const requestOpen = (page: string, opts: { symbol?: string; tab?: string } = {}) =>
  setUi({ open: { page, symbol: opts.symbol?.toUpperCase().trim(), tab: opts.tab, n: ++openCount } });
