/** "Kiran finished" notices: what changed in the team's background jobs since the last look. Pure, so it can be tested without the app. */
import type { Goal } from "./goalApi";

/** tone "phone": a task the owner sent from WhatsApp or Telegram has just arrived on this PC. who: the employee's name. */
export type JobNotice = { id: string; goalId: string; tone: "done" | "attention" | "phone"; text: string; who?: string };
const WORKING = new Set(["queued", "running", "awaiting_approval"]);
/** native_hosted adds the PC's own instructions after the owner's words, starting with this. */
const PHONE_TAIL = "\n\n(Sent by the owner from their phone.";

const clip = (text: string, size: number) => { const line = text.replace(/\s+/g, " ").trim(); return line.length > size ? line.slice(0, size - 1) + "…" : line; };

/** What a task is about in the owner's words: a phone task without the instructions Smara adds for the PC. */
export function taskWords(goal: Pick<Goal, "spec">): string {
  const objective = String(goal.spec.objective || "");
  const cut = objective.indexOf(PHONE_TAIL);
  return (cut >= 0 ? objective.slice(0, cut) : objective).trim();
}
export const fromPhone = (goal: Pick<Goal, "spec">) => !!goal.spec.from_phone;

/**
 * previous: job id -> state from the last snapshot, or null for the first snapshot (it only sets the baseline, so opening the app
 * does not announce old work). Returns the new state map and a notice for each job that just finished, needs you, or paused,
 * and for each task that just came from the owner's phone.
 */
export function jobNotices(previous: Record<string, string> | null, goals: Goal[], nameOf: (agentId: string | undefined) => string): { states: Record<string, string>; notices: JobNotice[] } {
  const states: Record<string, string> = {};
  const notices: JobNotice[] = [];
  for (const goal of goals) {
    states[goal.id] = goal.state;
    const before = previous?.[goal.id];
    const phone = fromPhone(goal) && !goal.spec.parent;
    if (phone && previous && !before && WORKING.has(goal.state)) {
      notices.push({ id: `${goal.id}:arrived`, goalId: goal.id, tone: "phone", text: `New task from your phone: ${clip(taskWords(goal), 140)}` });
      continue;
    }
    if (!before || !WORKING.has(before) || before === goal.state) continue;
    const who = phone ? "Your phone task" : nameOf(goal.spec.agent_id);
    const summary = String(goal.checkpoint?.summary || "").trim();
    if (goal.state === "ready_for_review" || goal.state === "completed") {
      if (/^NOTHING_NEW/i.test(summary)) continue;       // a quiet watch is not news
      notices.push({ id: `${goal.id}:${goal.state}`, goalId: goal.id, tone: "done", who, text: `${who} ${phone ? "is done" : "finished"}: ${clip(summary || taskWords(goal), 140)}` });
    } else if (goal.state === "blocked") {
      notices.push({ id: `${goal.id}:${goal.state}`, goalId: goal.id, tone: "attention", who, text: `${who} needs attention: ${clip(goal.detail || taskWords(goal), 140)}` });
    } else if (goal.state === "paused") {
      const text = goal.needs_more ? `${phone ? "Your phone task" : `${who}'s job`} is waiting for you to tap Keep going` : `${phone ? "Your phone task" : `${who}'s job`} paused: ${clip(goal.detail || taskWords(goal), 140)}`;
      notices.push({ id: `${goal.id}:${goal.state}`, goalId: goal.id, tone: "attention", who, text });
    }
  }
  return { states, notices };
}

export type Waiting = { key: string; goalId: string; action: "keep_going" | "resume" | "open"; label: string; text: string };
const WAITING_SECONDS = 3 * 86_400;

/** Why a stuck job stopped, in words: the runner's own wording means nothing to the owner. */
function problem(detail: string, next: string): string {
  if (detail.startsWith("Two cycles produced no new")) return "it was going round without getting further and needs a hint";
  if (detail && !detail.startsWith("Cycle interrupted")) return clip((next || detail).replace(/[A-Za-z]:\\(?:[^\\\s]+\\)+/g, ""), 160);
  if (/429|RateLimit/i.test(detail)) return "the AI service was busy";
  return /Timeout/i.test(detail) ? "it ran out of time" : "it hit a problem and stopped";
}

/** What is waiting for the owner right now, read from the jobs' states rather than their changes, so it is still shown after a
 *  restart: an OK they owe, more steps a job needs, or a problem it could not get past. Phone tasks ask on the phone. */
export function needsYou(goals: Goal[], now: number, hidden: Set<string>, nameOf: (agentId: string | undefined) => string): Waiting[] {
  const found: Waiting[] = [];
  for (const goal of goals) {
    if (fromPhone(goal)) continue;
    const asks = goal.state === "awaiting_approval";
    // The background worker carries these on by itself, so each is shown only when it is still there a little later. A pause
    // the owner pressed is theirs and is never listed.
    const paused = goal.state === "paused" && !goal.lease && !String(goal.detail || "").startsWith("Paused by user");
    const more = paused && !!goal.needs_more && now - goal.updated > 5;
    const cut = paused && !more && /^(Interrupted supervisor|Supervisor stopped)/.test(String(goal.detail || "")) && now - goal.updated > 60;
    const stuck = goal.state === "blocked" && !goal.lease;
    const found_ = goal.state === "ready_for_review" && !!goal.holding;
    if (!(asks || more || cut || stuck || found_) || (!asks && now - goal.updated > WAITING_SECONDS)) continue;
    const key = `${goal.id}:${goal.state}:${Math.floor(goal.updated)}`;
    if (hidden.has(key)) continue;
    const who = nameOf(goal.spec.agent_id), task = clip(taskWords(goal), 80);
    found.push(asks ? { key, goalId: goal.id, action: "open", label: "Answer", text: `${who} is waiting for your OK: ${task}` }
      : found_ ? { key, goalId: goal.id, action: "open", label: "Look", text: `${who}'s watch found something. It carries on once you have looked: ${task}` }
      : cut ? { key, goalId: goal.id, action: "resume", label: "Keep going", text: `${who} was cut off again when Smara restarted: ${task}` }
      : more ? { key, goalId: goal.id, action: "keep_going", label: "Keep going", text: `${who} isn't finished and needs your OK to carry on: ${task}` }
      : { key, goalId: goal.id, action: "keep_going", label: "Try again", text: `${who} is stuck on “${task}”: ${problem(String(goal.detail || ""), String(goal.checkpoint?.next_step || ""))}` });
  }
  return found;
}

/** Jobs handed out with team_delegate: task id -> the chat that handed it out and when it was seen (seconds). Kept across restarts. */
export type Handed = Record<string, { thread: string; at: number }>;
const TASK_ID = /"task_id"\s*:\s*"([A-Za-z0-9_-]{1,64})"/;
const FINISHED_READ = /"state"\s*:\s*"(ready_for_review|completed|blocked)"/;
const KEEP_SECONDS = 3 * 86_400;

/** The jobs this chat handed out, read from its own team_delegate steps. */
export function handedIn(items: { tool?: string; text: string }[], thread: string, handed: Handed, now: number): Handed {
  const next: Handed = {};
  for (const [id, entry] of Object.entries(handed)) if (now - entry.at < KEEP_SECONDS) next[id] = entry;
  for (const item of items) {
    if (item.tool !== "team_delegate") continue;
    const id = TASK_ID.exec(item.text)?.[1];
    if (id && !next[id] && !handed[id]) next[id] = { thread, at: now };
  }
  return next;
}

/** Jobs handed out in this chat that have finished or got stuck and that the manager has not heard about: the open chat continues
 *  with each, so "tell me when Scout is done" is kept without the owner asking again. Worked out from the jobs' states, not from
 *  the moment they changed, so a job that finished while the owner was in another chat, or while Smara was closed, still
 *  reports when they come back. A report the manager already read itself (team_result after it ended) counts as told. */
export function reportsDue(goals: Goal[], handed: Handed, thread: string, reported: Set<string>, items: { tool?: string; text: string }[],
  nameOf: (agentId: string | undefined) => string): { due: JobNotice[]; read: string[] } {
  const due: JobNotice[] = [];
  const read: string[] = [];
  for (const goal of goals) {
    const entry = handed[goal.id];
    // A job that had already ended when this chat's hand-over was first seen (an old chat opened again) is old news.
    if (entry?.thread !== thread || reported.has(goal.id) || goal.updated < entry.at - 60) continue;
    const summary = String(goal.checkpoint?.summary || "").trim();
    const done = (goal.state === "ready_for_review" || goal.state === "completed") && !/^NOTHING_NEW/i.test(summary);
    if (!done && goal.state !== "blocked") continue;
    if (items.some(item => item.tool === "team_result" && item.text.includes(goal.id) && FINISHED_READ.test(item.text))) { read.push(goal.id); continue; }
    const who = nameOf(goal.spec.agent_id);
    due.push(done ? { id: `${goal.id}:report`, goalId: goal.id, tone: "done", who, text: `${who} finished: ${clip(summary || taskWords(goal), 140)}` }
      : { id: `${goal.id}:report`, goalId: goal.id, tone: "attention", who, text: `${who} needs attention: ${clip(goal.detail || taskWords(goal), 140)}` });
  }
  return { due, read };
}

/** The message that continues the chat. Short, in the owner's voice, and it names the task so the manager reads the right report.
 *  The chat shows it as a "<who> finished the job" line (nativeView REPORT_BACK), so change both together. */
export function reportBackText(note: JobNotice): string {
  const who = note.who || note.text.split(/ (?:finished|needs attention):/)[0] || "The employee";
  return note.tone === "attention"
    ? `${who} is stuck (task ${note.goalId}). Read the report and tell me what is needed to finish it.`
    : `${who} is done (task ${note.goalId}). Read the report and give me the answer I asked for.`;
}
