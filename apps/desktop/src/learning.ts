/** Skills that learn themselves: when to offer "Save how I did this", and how a matched skill shows in the chat. Pure helpers. */
import type { ViewItem } from "./nativeView";

/** What the "Save how I did this" button sends. The engine's skill brief tells the model to answer a message that starts like this. */
export const SKILL_OFFER_MESSAGE = "Save how you did this as a skill, so next time is faster. Use the steps you really ran, with the exact file names, columns and order.";
/** A job needs at least this many steps before the offer shows; a quick answer is not worth a skill. */
export const MIN_STEPS_FOR_OFFER = 4;

/** The team and skill tools are bookkeeping, not the job itself. */
const BOOKKEEPING = /^(team_|skill_|job_plan|computer_request_access)/;

/** The line shown above a message that was answered with one of the owner's skills. */
export const usingSkillLine = (name: string) => `Using your skill: ${name}`;

const STEP_KINDS = new Set(["commandExecution", "mcpToolCall", "fileChange", "webSearch", "browserStep", "dynamicToolCall"]);

/**
 * The offer to save the job just finished, or null. It needs a finished answer after at least a few real steps, no skill already in
 * play (a skill was used, or is being saved), and not the owner's own "save this" message.
 */
export function skillOffer(items: ViewItem[], busy: boolean): { key: string; steps: number } | null {
  if (busy || !items.length) return null;
  const last = items[items.length - 1];
  if (last.kind !== "assistant" || !last.text.trim()) return null;
  let start = items.length - 1;
  while (start >= 0 && items[start].kind !== "user") start--;
  const asked = start >= 0 ? items[start] : null;      // the runtime normally echoes the owner's message; if it did not, count from the top
  if (asked && (asked.skill || asked.text.startsWith("Save how you did this"))) return null;
  let steps = 0;
  for (const item of items.slice(start + 1)) {
    if (!STEP_KINDS.has(item.kind)) continue;
    if (item.kind === "mcpToolCall" && BOOKKEEPING.test(item.tool ?? "")) {
      if (/^(skill_|job_plan)/.test(item.tool ?? "")) return null;    // already saved, or split into parts: nothing to offer
      continue;
    }
    if (item.status !== "failed") steps++;
  }
  return steps >= MIN_STEPS_FOR_OFFER ? { key: last.id, steps } : null;
}

/** "Used 5 times · finished without trouble 4 times · changed 2 times" in plain words. */
export function skillStory(skill: { uses: number; successes?: number; version: number }): string {
  const times = (n: number) => (n === 1 ? "1 time" : `${n} times`);
  const parts = [skill.uses ? `Used ${times(skill.uses)}` : "Not used yet"];
  if (skill.uses && skill.successes) parts.push(`finished without trouble ${times(skill.successes)}`);
  if (skill.version > 1) parts.push(`improved ${skill.version - 1} ${skill.version === 2 ? "time" : "times"} after your corrections`);
  return parts.join(" · ");
}
