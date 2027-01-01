// Words for the Automations page and the live line on job cards. Pure functions, so they are tested without the app.

export type TriggerKind = "folder" | "email" | "odoo";
export type Trigger = {
  id: string; name: string; employee: string; employee_name: string; kind: TriggerKind; when: string; task: string; skill: string;
  state: "active" | "paused" | "stopped"; per_day: number; fires: number; last_fired: number | null; last_check: number | null;
  error: string; waiting: string; last_job: string; last_job_state: string; recent: { label: string; goal_id: string; at: number }[];
};

export const KIND_WORDS: Record<TriggerKind, { icon: string; title: string }> = {
  folder: { icon: "📁", title: "A new file in a folder" },
  email: { icon: "✉️", title: "A new email" },
  odoo: { icon: "🧾", title: "A new record in Odoo" },
};

/** "just now", "5 min ago", "3 h ago", "yesterday", "4 Jan". */
export function ago(seconds: number | null | undefined, now = Date.now() / 1000): string {
  if (!seconds) return "never";
  const gap = Math.max(0, now - seconds);
  if (gap < 60) return "just now";
  if (gap < 3600) return `${Math.floor(gap / 60)} min ago`;
  if (gap < 86400) return `${Math.floor(gap / 3600)} h ago`;
  if (gap < 2 * 86400) return "yesterday";
  return new Date(seconds * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/** The one line under a trigger: how it is doing, in the owner's words. An error or a hold comes first. */
export function triggerStatus(trigger: Trigger, now = Date.now() / 1000): { text: string; tone: "ok" | "warn" | "muted" } {
  if (trigger.state === "stopped") return { text: "Stopped", tone: "muted" };
  if (trigger.state === "paused") return { text: "Paused: nothing new is picked up until you turn it back on", tone: "muted" };
  if (trigger.error) return { text: trigger.error, tone: "warn" };
  if (trigger.waiting) return { text: `New items wait: ${trigger.waiting}`, tone: "warn" };
  const jobs = trigger.fires === 1 ? "1 job" : `${trigger.fires} jobs`;
  if (["blocked", "awaiting_approval", "paused"].includes(trigger.last_job_state))
    return { text: `Watching · ${jobs} so far · the last one needs you in ${trigger.employee_name}'s chat`, tone: "warn" };
  if (!trigger.fires) return { text: `Watching · nothing new yet · looked ${ago(trigger.last_check, now)}`, tone: "ok" };
  return { text: `Watching · ${jobs} so far · last ${ago(trigger.last_fired, now)}`, tone: "ok" };
}

/** The sentence on the card: "When a new PDF file lands in D:\Bills, Isha enters each bill". */
export function triggerSentence(trigger: Trigger): string {
  const task = trigger.task.replace(/\s+/g, " ").trim();
  const short = task.length > 140 ? `${task.slice(0, 139)}…` : task;
  return `When ${trigger.when}, ${trigger.employee_name}: ${short.charAt(0).toLowerCase()}${short.slice(1)}`;
}

/** "2 min 05 s", "1 h 12 min": how long a job has been working. */
export function elapsed(fromSeconds: number | null | undefined, now = Date.now() / 1000): string {
  if (!fromSeconds) return "";
  const gap = Math.max(0, Math.floor(now - fromSeconds));
  if (gap < 60) return `${gap} s`;
  if (gap < 3600) return `${Math.floor(gap / 60)} min ${String(gap % 60).padStart(2, "0")} s`;
  return `${Math.floor(gap / 3600)} h ${Math.floor((gap % 3600) / 60)} min`;
}

type GoalLike = { state: string; detail?: string; updated?: number;
  events?: { seq?: number; kind: string; created?: number; body?: { summary?: string } }[] };

const STALE_S = 90;

/** What a job card shows while it works: the live line, how long ago it last moved, and a few earlier steps. A job that waits
 * for the owner says what it waits for (`ask`, the card's own words), so the owner sees a card stopped it, not a fault. */
export function liveLine(goal: GoalLike, now = Date.now() / 1000, ask = ""):
  { now: string; tone: "working" | "waiting" | "quiet" | "idle"; since: string; earlier: string[] } {
  const steps = (goal.events ?? []).filter(e => e.kind === "activity" && e.body?.summary).map(e => e.body!.summary as string);
  const earlier = [...new Set(steps.slice(0, -1).reverse())].filter(s => s !== goal.detail && !/^(Thinking about the next step|Working out the next steps|Checking the result)$/.test(s)).slice(0, 3);
  if (goal.state === "awaiting_approval") {
    const first = ask.split("\n").find(line => line.trim()) ?? "";
    const words = first.length > 120 ? `${first.slice(0, 119)}…` : first;
    return { now: words ? `Stopped for your OK: ${words}` : "Stopped for your OK", tone: "waiting", since: "", earlier };
  }
  if (goal.state !== "running") return { now: goal.detail || "", tone: "idle", since: "", earlier };
  const quiet = goal.updated ? now - goal.updated > STALE_S : false;
  return { now: goal.detail || "Starting", tone: quiet ? "quiet" : "working", since: goal.updated ? ago(goal.updated, now) : "", earlier };
}
