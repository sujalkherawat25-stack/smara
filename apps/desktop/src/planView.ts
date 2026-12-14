/** One big job split into parts: what each part is doing, in plain words, and the one answer at the end. Pure helpers. */
import type { Goal } from "./goalApi";

export type PartTone = "done" | "working" | "waiting" | "needs" | "problem" | "stopped";
export type PlanPart = { id: string; title: string; tone: PartTone; words: string; canRetry: boolean };
export type PlanProgress = {
  title: string; parts: PlanPart[]; done: number; total: number; finished: boolean; stopped: boolean; needsYou: boolean;
  /** Something is still running or waiting, so the Stop button makes sense. */
  open: boolean; answer: string; /** The step whose report is the answer, so the app can read it in full. */ answerId: string; headline: string;
};

const DONE = new Set(["completed", "ready_for_review"]);
const clip = (text: string, size: number) => { const line = text.replace(/\s+/g, " ").trim(); return line.length > size ? line.slice(0, size - 1) + "…" : line; };

/** The parts of one plan in the order they were made, the combining step last. Null while none of them can be seen yet. */
export function planProgress(goals: Goal[], planId: string): PlanProgress | null {
  const mine = goals.filter(goal => goal.spec.plan === planId);
  if (!mine.length) return null;
  const parts0 = [...mine.filter(goal => !goal.spec.answer), ...mine.filter(goal => goal.spec.answer)];
  const name = (id: string) => parts0.find(goal => goal.id === id)?.spec.part_title || "an earlier part";
  const needed = new Set(mine.flatMap(goal => goal.spec.after ?? []));
  const parts: PlanPart[] = parts0.map(goal => {
    const title = goal.spec.part_title || clip(goal.spec.objective, 60);
    const waiting = (goal.spec.after ?? []).filter(id => { const earlier = mine.find(other => other.id === id); return earlier && !DONE.has(earlier.state); });
    if (DONE.has(goal.state)) return { id: goal.id, title, tone: "done", words: "Done", canRetry: false };
    if (goal.state === "stopped") return { id: goal.id, title, tone: "stopped", words: "Stopped", canRetry: false };
    if (goal.state === "awaiting_approval") return { id: goal.id, title, tone: "needs", words: "Waiting for your OK", canRetry: false };
    if (goal.state === "blocked" || goal.state === "paused") {
      return { id: goal.id, title, tone: "problem", words: "This part could not finish. Try it again?", canRetry: !goal.lease };
    }
    if (goal.state === "queued" && waiting.length) return { id: goal.id, title, tone: "waiting", words: `Waits for ${waiting.map(name).join(" and ")}`, canRetry: false };
    return { id: goal.id, title, tone: goal.state === "running" ? "working" : "waiting", words: goal.state === "running" ? "Working on it" : "Starting soon", canRetry: false };
  });
  const done = parts.filter(part => part.tone === "done").length;
  const stopped = parts.some(part => part.tone === "stopped") && !parts.some(part => ["working", "waiting", "needs"].includes(part.tone));
  const finished = done === parts.length;
  // The answer is the combining step; with a single last part, that part is the answer already.
  const last = mine.find(goal => goal.spec.answer) ?? (mine.filter(goal => !needed.has(goal.id)).length === 1 ? mine.find(goal => !needed.has(goal.id)) : undefined);
  const answer = finished && last ? String(last.checkpoint?.summary ?? "").trim() : "";
  const answerId = finished && last ? last.id : "";
  const open = parts.some(part => ["working", "waiting", "needs", "problem"].includes(part.tone));
  const needsYou = parts.some(part => part.tone === "needs" || part.tone === "problem");
  const title = mine[0].spec.plan_title || "Your job";
  const headline = finished ? "All done" : stopped ? "Stopped" : needsYou ? "Needs you" : `${done} of ${parts.length} done`;
  return { title, parts, done, total: parts.length, finished, stopped, needsYou, open, answer, answerId, headline };
}
