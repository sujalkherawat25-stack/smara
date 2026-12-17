/** Pure helpers for showing a background task as a chat: what was asked, the steps it took, what it said. */
import type { Goal } from "./goalApi";
import { displayItem, type NativeTurn, type ViewItem } from "./nativeView";

/** True for the engine's own end-of-round record (JSON with a "decision"): the report bubble says it in words. */
export function isCheckpointText(text: string): boolean {
  const body = text.trim().replace(/^```(?:json)?\s*/i, "").replace(/```$/, "").trim();
  if (!body.startsWith("{") || !body.endsWith("}")) return false;
  try { return "decision" in (JSON.parse(body) as Record<string, unknown>); } catch { return false; }
}

/** The task's saved conversation without the engine's prompts: tool steps and anything it said along the way. */
export function taskSteps(turns: NativeTurn[]): ViewItem[] {
  const out: ViewItem[] = [];
  for (const turn of turns) for (const entry of turn.items) {
    const item = displayItem(entry);
    if (item.kind === "user" || item.kind === "reasoning" || item.kind === "plan") continue;
    if (item.kind === "assistant" && (!item.text.trim() || isCheckpointText(item.text))) continue;
    out.push({ ...item, id: `task-${turn.id ?? ""}-${item.id}` });
  }
  return out;
}

/** What the task is about in the owner's words: a task from the phone without the instructions Smara adds for the PC
 *  (native_hosted puts them after "(Sent by the owner from their phone."). Same as jobNotices.taskWords. */
export function askedWords(goal: Pick<Goal, "spec">): string {
  const objective = String(goal.spec.objective || "");
  const cut = objective.indexOf("\n\n(Sent by the owner from their phone.");
  return (cut >= 0 ? objective.slice(0, cut) : objective).trim();
}

export const taskEnded = (goal: Pick<Goal, "state">) => goal.state === "completed" || goal.state === "stopped";
/** While these are the state, a message typed in the chat goes to the task as guidance. */
export const takesGuidance = (goal: Pick<Goal, "state">) => ["queued", "running", "awaiting_approval"].includes(goal.state);

/** A routine check that found nothing to report: not worth a place in the chat. */
const quietCheck = (goal: Goal) => /^NOTHING_NEW/i.test(String(goal.checkpoint?.summary || "").trim());

/** The task a chat shows: the one the owner opened, else its newest unfinished one, else one that ended in the last day,
 *  unless the owner has written in this chat since (then it would sit under their newer messages) or it was a quiet check. */
export function chatTask(goals: Goal[], chat: { threadId: string; agentId: string; defaultAgent: string; opened?: string; lastSent?: number }, nowSeconds: number): Goal | null {
  // A part of a planned job is shown by the job's own card in the manager's chat, not as that chat's task. A task from the
  // phone shows only when the owner opens it (from its notice or the board): shown by itself it took over whatever Smara
  // chat was open, and the owner's next message there went to the phone task instead of the chat.
  const mine = goals.filter(goal => goal.id === chat.opened || !(goal.spec.plan && chat.agentId === chat.defaultAgent))
    .filter(goal => goal.id === chat.opened || !goal.spec.from_phone)
    .filter(goal => goal.spec.origin_thread_id ? goal.spec.origin_thread_id === chat.threadId
      : (goal.spec.agent_id || chat.defaultAgent) === chat.agentId);
  const newest = [...mine].sort((a, b) => b.updated - a.updated);
  return newest.find(goal => goal.id === chat.opened)
    ?? newest.find(goal => !taskEnded(goal))
    ?? newest.find(goal => goal.state === "completed" && nowSeconds - goal.updated < 86_400 && !quietCheck(goal) && !((chat.lastSent ?? 0) > goal.updated))
    ?? null;
}

export function ago(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86_400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86_400)}d ago`;
}
