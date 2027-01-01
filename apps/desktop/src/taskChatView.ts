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
    if (item.kind === "assistant" && (!item.text.trim() || item.report || isCheckpointText(item.text))) continue;
    out.push({ ...item, id: `task-${turn.id ?? ""}-${item.id}` });
  }
  return out;
}

/** What the task is about in the owner's words: a task from the phone without the instructions Smara adds for the PC
 *  (native_hosted puts them after "(Sent by the owner from their phone."). Same as jobNotices.taskWords. */
export function askedWords(goal: Pick<Goal, "spec">): string {
  const objective = String(goal.spec.objective || "");
  const cut = objective.indexOf("\n\n(Sent by the owner from their phone.");
  const asked = (cut >= 0 ? objective.slice(0, cut) : objective).trim();
  // A job an automation started: the owner reads their own task and what arrived, not the rules the employee is given.
  return asked
    .replace(/\n\nDo it with your skill "([^"]+)": call skill_read and follow its steps\./, "\n\nWith the skill “$1”.")
    .replace(/\n\nThis job was started by the trigger "([^"]*)" the owner approved:[\s\S]*?\n\nWhat arrived:\n/,
      (_all, name: string) => `\n\nStarted by your automation “${shortPaths(name)}”.\n\nWhat arrived:\n`)
    // What arrived, by file name: the full path is in the job's own files and steps.
    .replace(/(\n\nStarted by your automation “[^”]*”\.\n\nWhat arrived:\n)([\s\S]*)$/, (_all, head: string, items: string) => head + shortPaths(items));
}

/** A folder named by its last part: older automations were named with the whole path ("…lands in C:\\Users\\…\\Bills"). */
export const shortPaths = (text: string) => text.replace(/[A-Za-z]:\\(?:[^\\"”]*\\)*([^\\"”]+)/g, "$1");

/** Why a job stopped, for the owner. The job runner writes its reason for a log ("Cycle interrupted while waiting for the
 *  model turn (RuntimeError) …"); jobs saved before now keep that wording, so it is read here rather than changed there. */
export function plainDetail(detail: string | undefined | null): string {
  const text = String(detail || "").trim();
  if (!text.startsWith("Cycle interrupted")) return text;
  if (/HTTP 429|RateLimit/i.test(text)) return "The AI model was busy, so the job stopped. Wait a few minutes, then press Resume.";
  if (/project folder is unavailable/i.test(text)) return "The project folder is not there any more, so the job stopped.";
  if (/native executable is unavailable|native runtime file/i.test(text)) return "A part of Smara could not start, so the job stopped. Restart Smara, then press Resume.";
  if (/Timeout/i.test(text)) return "The AI model took too long to answer, so the job stopped. Press Resume to try again.";
  if (/model turn|model profile/i.test(text)) return "The AI model did not answer, so the job stopped. Press Resume to try again.";
  return "The job stopped before finishing. Press Resume to try again.";
}

/** The job's last report, for the owner: an interrupted step writes a placeholder for the runner, not an answer. */
export function plainReport(summary: string | undefined | null): string {
  const text = String(summary || "").trim();
  return text.startsWith("Cycle interrupted before the final checkpoint")
    ? "I stopped before finishing, so this job is not done yet. The steps I finished are kept."
    : text;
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
