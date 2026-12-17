/** "Kiran finished" notices: what changed in the team's background jobs since the last look. Pure, so it can be tested without the app. */
import type { Goal } from "./goalApi";

export type JobNotice = { id: string; goalId: string; tone: "done" | "attention"; text: string };
const WORKING = new Set(["queued", "running", "awaiting_approval"]);

const clip = (text: string, size: number) => { const line = text.replace(/\s+/g, " ").trim(); return line.length > size ? line.slice(0, size - 1) + "…" : line; };

/**
 * previous: job id -> state from the last snapshot, or null for the first snapshot (it only sets the baseline, so opening the app
 * does not announce old work). Returns the new state map and a notice for each job that just finished, needs you, or paused.
 */
export function jobNotices(previous: Record<string, string> | null, goals: Goal[], nameOf: (agentId: string | undefined) => string): { states: Record<string, string>; notices: JobNotice[] } {
  const states: Record<string, string> = {};
  const notices: JobNotice[] = [];
  for (const goal of goals) {
    states[goal.id] = goal.state;
    const before = previous?.[goal.id];
    if (!before || !WORKING.has(before) || before === goal.state) continue;
    const who = nameOf(goal.spec.agent_id);
    const summary = String(goal.checkpoint?.summary || "").trim();
    if (goal.state === "ready_for_review" || goal.state === "completed") {
      if (/^NOTHING_NEW/i.test(summary)) continue;       // a quiet watch is not news
      notices.push({ id: `${goal.id}:${goal.state}`, goalId: goal.id, tone: "done", text: `${who} finished: ${clip(summary || goal.spec.objective, 140)}` });
    } else if (goal.state === "blocked") {
      notices.push({ id: `${goal.id}:${goal.state}`, goalId: goal.id, tone: "attention", text: `${who} needs attention: ${clip(goal.detail || goal.spec.objective, 140)}` });
    } else if (goal.state === "paused") {
      const text = goal.needs_more ? `${who}'s job is waiting for you to tap Keep going` : `${who}'s job paused: ${clip(goal.detail || goal.spec.objective, 140)}`;
      notices.push({ id: `${goal.id}:${goal.state}`, goalId: goal.id, tone: "attention", text });
    }
  }
  return { states, notices };
}

/** Jobs the manager handed out in this chat (team_delegate) and has not reported back on yet: the open chat continues with each
 *  one when it finishes, so "tell me when Scout is done" is kept without the owner asking again. */
export function reportsDue(notices: JobNotice[], items: { tool?: string; text: string }[], reported: Set<string>): JobNotice[] {
  const handedHere = items.filter(item => item.tool === "team_delegate");
  return notices.filter(note => note.tone === "done" && !reported.has(note.goalId) && handedHere.some(item => item.text.includes(note.goalId)));
}

/** The message that continues the chat. Short, in the owner's voice, and it names the task so the manager reads the right report.
 *  The chat shows it as a "<who> finished the job" line (nativeView REPORT_BACK), so change both together. */
export function reportBackText(note: JobNotice): string {
  const who = note.text.split(" finished:")[0] || "The employee";
  return `${who} is done (task ${note.goalId}). Read the report and give me the answer I asked for.`;
}
