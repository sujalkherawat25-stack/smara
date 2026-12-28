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
  lead_new: "New enquiries", quote_follow: "Quotation follow-ups",
  fee_overdue: "Fee reminders", docs_missing: "Document requests", deadline_soon: "Deadline reminders", deadline_missed: "Missed deadlines",
  follow_up_due: "Follow-ups", lead_step: "Enquiry follow-ups", lead_stale: "Lead follow-ups", client_welcome: "Welcome messages",
  routine: "From your routines",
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

// ------------------------------------------------------------------ pipeline and client pages
export const STAGES: Array<[string, string]> = [["new", "New"], ["contacted", "Contacted"], ["qualified", "Interested"],
  ["proposal", "Quotation sent"], ["negotiation", "Negotiating"], ["won", "Won"], ["lost", "Lost"]];
export const LOST_REASONS = ["Too expensive", "Chose someone else", "No answer", "Not now", "Not a fit"];

export const stageTitle = (stage: string) => STAGES.find(([key]) => key === stage)?.[1] ?? "Client";
export const money = (value: number) => rupees(value);

const PLAN_TITLES: Record<string, string> = { new_enquiry: "Following up this enquiry", quote: "Following up your quotation", new_client: "Welcoming a new client" };
export const planTitle = (plan: string) => PLAN_TITLES[plan] ?? "Following up";

const KIND_WORDS: Record<string, string> = { follow_up: "Follow up", call: "Call", meeting: "Meeting", visit: "Visit", task: "To do", stale: "Gone quiet" };
export const activityWord = (kind: string) => KIND_WORDS[kind] ?? "To do";

/** "Call · About the price", without saying "Call" twice when the words already start with it. */
export function activityLine(kind: string, what: string): string {
  if (kind === "stale") return what;
  const word = activityWord(kind);
  return what.toLowerCase().startsWith(word.toLowerCase()) ? what : `${word} · ${what}`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** "Today", "Tomorrow", "2 days late" or "30 Dec", for an ISO date against today's ISO date. */
export function dayLabel(iso: string, today: string): string {
  if (!iso) return "";
  const days = Math.round((Date.parse(`${iso}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86400000);
  if (days === 0) return "Today";
  if (days === 1) return "Tomorrow";
  if (days < 0) return days === -1 ? "Yesterday" : `${-days} days late`;
  const [, month, day] = iso.split("-").map(Number);
  return `${day} ${MONTHS[month - 1]}`;
}

export function todayIso(now = new Date()): string {
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

export type ClientFacts = {
  kind: string; stage: string; quotes: Array<{ number: string; state: string }>;
  open_follow_ups: Array<{ kind: string; due: string }>; invoices: Array<{ amount: number; paid: number; due: string }>;
};

/** The messages that make sense for this person right now, the likeliest first. */
export function messageChoices(client: ClientFacts, today: string): Array<{ template: string; label: string }> {
  const out: Array<{ template: string; label: string }> = [];
  const lead = client.kind === "lead" && !["won", "lost"].includes(client.stage);
  if (client.quotes.some(q => q.state === "draft")) out.push({ template: "quote_send", label: "Send quotation" });
  if (client.quotes.some(q => q.state === "sent")) out.push({ template: "quote_follow_up", label: "Follow up quotation" });
  if (client.open_follow_ups.some(f => f.kind === "meeting" && f.due >= today)) out.push({ template: "meeting_invite", label: "Send meeting invite" });
  const quoted = client.quotes.some(q => q.state === "sent" || q.state === "draft");     // then the quotation is what to talk about
  if (lead && client.stage === "new") out.push({ template: "lead_welcome", label: "Send first reply" });
  if (lead && client.stage !== "new" && !quoted) out.push({ template: "lead_follow_up", label: "Send follow-up" });
  if (client.invoices.some(i => i.paid < i.amount && i.due < today)) out.push({ template: "fee_reminder", label: "Remind about payment" });
  if (client.kind === "client") out.push({ template: "welcome_client", label: "Send welcome" });
  return out;
}

export type QuoteRow = { description: string; qty: string; rate: string; gst: string };
const figure = (text: string, fallback: number) => text.trim() === "" ? fallback : Number(text.replace(/,/g, ""));

/** The running total shown while a quotation is being written, and the items as the desk takes them (blank rows dropped). */
export function quoteDraft(rows: QuoteRow[]): { items: Array<{ description: string; qty: number; rate: number; gst: number }>; total: number; problem: string } {
  const items = rows.filter(row => row.description.trim() || row.rate.trim())
    .map(row => ({ description: row.description.trim(), qty: figure(row.qty, 1), rate: figure(row.rate, NaN), gst: figure(row.gst, 0) }));
  const good = items.filter(i => i.description && i.qty > 0 && i.rate >= 0 && i.gst >= 0 && i.gst <= 40);
  const total = good.reduce((sum, i) => sum + i.qty * i.rate * (1 + i.gst / 100), 0);
  const problem = !items.length ? "Add at least one item." : good.length < items.length ? "Each item needs a name, a quantity and a rate (GST 0 to 40)." : "";
  return { items, total: Math.round(total * 100) / 100, problem };
}
