// The client desk window in words: the few numbers on top, what needs the owner's eye, and the waiting messages grouped by kind.
// Pure functions, so they are tested without the window.

export type Tile = { key: string; value: string; label: string; tone?: "warn" };
export type Alert = { key: string; text: string };
export type WaitingItem = { id: string; why: string; client?: string; to?: string; subject?: string; text?: string; kind?: string; channel?: string };
export type WaitingGroup = { kind: string; title: string; items: WaitingItem[] };

const rupees = (value: number) => `₹${Math.round(value).toLocaleString("en-IN")}`;

/** The numbers worth a glance: clients and fees always, the rest only when there is something. */
export function deskTiles(summary: Record<string, number>): Tile[] {
  const tiles: Tile[] = [{ key: "clients", value: String(summary.clients ?? 0), label: (summary.clients ?? 0) === 1 ? "client" : "clients" }];
  const fees = summary.fees_overdue ?? 0;
  tiles.push({ key: "fees", value: rupees(fees), label: "fees overdue", ...(fees > 0 ? { tone: "warn" as const } : {}) });
  const more: Array<[string, number, string, string]> = [
    ["filings", summary.filings_this_week ?? 0, "filing due this week", "filings due this week"],
    ["documents", summary.documents_missing ?? 0, "document to come", "documents to come"],
    ["follow_ups", summary.follow_ups_due ?? 0, "follow-up due", "follow-ups due"],
    ["leads", summary.leads ?? 0, "open lead", "open leads"],
  ];
  for (const [key, count, one, many] of more) if (count > 0) tiles.push({ key, value: String(count), label: count === 1 ? one : many });
  return tiles;
}

/** Things that need the owner's eye, in one plain line each. */
export function deskAlerts(summary: Record<string, number>, who = "your client desk employee"): Alert[] {
  const alerts: Alert[] = [];
  if (summary.filings_overdue) alerts.push({ key: "late", text: `${summary.filings_overdue} filing${summary.filings_overdue === 1 ? " is" : "s are"} past the due date.` });
  if (summary.conflicts) alerts.push({ key: "conflicts", text: `${summary.conflicts} client detail${summary.conflicts === 1 ? " differs" : "s differ"} between your sheets. The book kept the old one; ask ${who} to show you.` });
  if (summary.unknown_sends) alerts.push({ key: "unknown", text: `${summary.unknown_sends} message${summary.unknown_sends === 1 ? "" : "s"} may not have gone (sending was cut off). Smara will not send ${summary.unknown_sends === 1 ? "it" : "them"} again by itself.` });
  return alerts;
}

const KIND_TITLES: Record<string, string> = {
  fee_overdue: "Fee reminders", docs_missing: "Document requests", deadline_soon: "Deadline reminders", deadline_missed: "Missed deadlines",
  follow_up_due: "Follow-ups", lead_stale: "Lead follow-ups", routine: "From your routines",
};
const KIND_ORDER = Object.keys(KIND_TITLES);

/** Waiting messages grouped by what they are (fee reminders, document requests, ...), biggest need first in a fixed order. */
export function groupWaiting(items: WaitingItem[]): WaitingGroup[] {
  const groups = new Map<string, WaitingItem[]>();
  for (const item of items) {
    const kind = item.kind && KIND_TITLES[item.kind] ? item.kind : "other";
    groups.set(kind, [...(groups.get(kind) ?? []), item]);
  }
  return [...groups.entries()]
    .sort(([a], [b]) => (KIND_ORDER.indexOf(a) + 1 || 99) - (KIND_ORDER.indexOf(b) + 1 || 99))
    .map(([kind, list]) => ({ kind, title: KIND_TITLES[kind] ?? "Other messages", items: list }));
}

/** "Email · a@b.example" or "WhatsApp · 98xxxxxx12". */
export function channelLine(item: { channel?: string; to?: string }): string {
  return `${item.channel === "whatsapp" ? "WhatsApp" : "Email"}${item.to ? ` · ${item.to}` : ""}`;
}

/** The first letter of a name for a round avatar. */
export function initial(name: string | undefined): string {
  return (name ?? "").trim().charAt(0).toUpperCase() || "S";
}
