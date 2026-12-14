/** Which chats are working, waiting for the owner, or finished while the owner was looking at another chat.
 *
 * The open chat's own transcript lives in NativeApp's state. Every other chat keeps running inside the engine; all this
 * file tracks is the small amount the sidebar needs: working / needs you / finished. It changes only when a turn starts or
 * ends or a request arrives, never per streamed word, so it costs nothing to keep for every chat. */

export type Run = {
  /** A turn is running in this chat. */
  busy: boolean;
  /** When that turn started, so the working line keeps counting from the real start after the owner comes back. */
  since: number;
  /** The turn ended while the owner was in another chat: a dot on the chat until it is opened. */
  done: boolean;
  /** The turn ended without finishing (stopped or failed). */
  failed: boolean;
};
export type Runs = Record<string, Run>;
export type Badge = "needs-you" | "working" | "done" | "failed" | null;

type Message = { method?: string; params?: Record<string, unknown> };

const same = (a: Run | undefined, b: Run) => !!a && a.busy === b.busy && a.since === b.since && a.done === b.done && a.failed === b.failed;

/** Folds one engine message into the table. Returns the same object when nothing changed, so React does not re-render. */
export function applyRun(runs: Runs, message: Message, selected: string, now: number): Runs {
  const thread = typeof message.params?.threadId === "string" ? message.params.threadId : "";
  if (!thread) return runs;
  if (message.method === "turn/started") {
    const next: Run = { busy: true, since: now, done: false, failed: false };
    return same(runs[thread], next) ? runs : { ...runs, [thread]: next };
  }
  if (message.method === "turn/completed") {
    const status = String((message.params?.turn as { status?: unknown } | undefined)?.status ?? "completed");
    const next: Run = { busy: false, since: 0, done: thread !== selected, failed: thread !== selected && status !== "completed" };
    return same(runs[thread], next) ? runs : { ...runs, [thread]: next };
  }
  return runs;
}

/** The chat the owner just opened has nothing left to flag. */
export function opened(runs: Runs, thread: string): Runs {
  const run = runs[thread];
  if (!run || (!run.done && !run.failed)) return runs;
  return { ...runs, [thread]: { ...run, done: false, failed: false } };
}

/** The chats that have an unanswered request, from the list the window already keeps. */
export function waitingChats(approvals: { params: Record<string, unknown> }[]): Set<string> {
  const ids = new Set<string>();
  for (const approval of approvals) if (typeof approval.params.threadId === "string") ids.add(approval.params.threadId);
  return ids;
}

/** What the sidebar shows for one chat. A request outranks everything: the chat cannot go on without the owner. */
export function badgeFor(thread: string, runs: Runs, waiting: Set<string>): Badge {
  if (waiting.has(thread)) return "needs-you";
  const run = runs[thread];
  if (run?.busy) return "working";
  if (run?.failed) return "failed";
  if (run?.done) return "done";
  return null;
}

/** The strongest badge among several chats (one employee can have more than one). */
export function strongest(badges: Badge[]): Badge {
  for (const wanted of ["needs-you", "working", "failed", "done"] as const) if (badges.includes(wanted)) return wanted;
  return null;
}

/** Chats other than the open one that are still working: what a restart of the engine would cut off. */
export function workingElsewhere(runs: Runs, selected: string): string[] {
  return Object.entries(runs).filter(([id, run]) => run.busy && id !== selected).map(([id]) => id);
}

/** Plain words for the sidebar line under an employee's name. */
export function badgeText(badge: Badge): string {
  return badge === "needs-you" ? "Needs your OK" : badge === "working" ? "Working…" : badge === "failed" ? "Stopped — open to see why" : badge === "done" ? "Finished — open to see" : "";
}
