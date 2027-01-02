import type { BrowserSessions } from "./handoff";

/** What the owner did in the Browser pane, as Smara's own browser takes it. Positions are 0 to 1 across the picture. */
export type Did = { kind: "click" | "wheel" | "text" | "key" | "back" | "reload"; x?: number; y?: number; dy?: number; double?: boolean; text?: string; key?: string };
export type Look = { seq: number; url: string; title: string; paused: boolean; open: boolean; frame?: string };

/** Browsers that can be shown, newest last as the app lists them. */
export function liveBrowsers(value: BrowserSessions | null | undefined): string[] {
  return (value?.sessions ?? []).filter(item => item.live && !item.stopped && item.alive !== false).map(item => item.id);
}

/** How often this chat opened a page in Smara's own browser. */
export function pagesOpened(items: { kind: string; text: string; status?: string }[]): number {
  return items.filter(item => item.kind === "mcpToolCall" && item.text.startsWith("Browser · open") && item.status !== "failed").length;
}

/** Where on the page a point of the picture is. */
export function pointIn(box: { left: number; top: number; width: number; height: number }, x: number, y: number): { x: number; y: number } {
  const part = (value: number, size: number) => size > 0 ? Math.min(1, Math.max(0, value / size)) : 0;
  return { x: part(x - box.left, box.width), y: part(y - box.top, box.height) };
}

const KEYS = new Set(["Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown"]);

/** A key press as the page should get it; null for keys the pane leaves alone (Ctrl+V comes as a paste). */
export function keyed(event: { key: string; ctrlKey: boolean; altKey: boolean; metaKey: boolean; shiftKey: boolean; altGraph?: boolean }): Did | null {
  const typing = event.key.length === 1 && (event.altGraph || (!event.ctrlKey && !event.altKey && !event.metaKey));
  if (typing) return { kind: "text", text: event.key };
  if (event.ctrlKey && !event.altKey && ["a", "c", "x", "z"].includes(event.key.toLowerCase())) return { kind: "key", key: "Control+" + event.key.toLowerCase() };
  if (event.ctrlKey || event.altKey || event.metaKey || !KEYS.has(event.key)) return null;
  return { kind: "key", key: event.key === "Tab" && event.shiftKey ? "Shift+Tab" : event.key };
}

/** Adds to what waits to be sent: fast typing and scrolling join into one. */
export function queued(waiting: Did[], next: Did): Did[] {
  const last = waiting[waiting.length - 1];
  if (last && last.kind === "text" && next.kind === "text") return [...waiting.slice(0, -1), { kind: "text", text: (last.text ?? "") + (next.text ?? "") }];
  if (last && last.kind === "wheel" && next.kind === "wheel") return [...waiting.slice(0, -1), { ...next, dy: (last.dy ?? 0) + (next.dy ?? 0) }];
  return [...waiting, next];
}
