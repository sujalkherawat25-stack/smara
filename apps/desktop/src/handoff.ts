/** The pause Smara puts on its own browser so the owner can sign in. Only the owner lifts it, from the chat. */
export type BrowserSessions = { sessions?: { id: string; paused?: boolean; stopped?: boolean; alive?: boolean; live?: boolean }[] };

/** How often this chat handed the browser to the owner (a changed number means: look again). */
export function handoffsAsked(items: { kind: string; text: string; status?: string }[]): number {
  return items.filter(item => item.kind === "mcpToolCall" && item.text.startsWith("Browser · handoff") && item.status !== "failed").length;
}

/** Browsers still waiting for the owner. One whose helper has gone cannot be resumed, so it is not offered. */
export function waitingBrowsers(value: BrowserSessions | null | undefined): string[] {
  return (value?.sessions ?? []).filter(item => item.paused && !item.stopped && item.alive !== false).map(item => item.id);
}
