/** Teach by showing (the Teach panel): types and small helpers for a recording of the owner's own browser steps. */

export type TeachStep = { n: number; text: string; kind?: string };
export type TeachInput = { name: string; example: string };
/** The recording written up as a skill, for the owner to change and save. `by` is "steps" when no AI model could be reached. */
export type TeachDraft = { name: string; when_to_use: string; inputs: TeachInput[]; steps: string[]; checks: string[]; output: string; never: string[]; by?: "ai" | "steps" };
export type TeachState = { state: "idle" | "recording" | "stopped" | "failed"; detail: string; start_url: string; goal?: string; view?: string; seconds?: number; limit?: number;
  steps: TeachStep[]; count: number; draft?: TeachDraft | null; saved?: { name: string; version: number } };

/** "example.com/orders" becomes "https://example.com/orders"; anything else is left for the server to refuse. */
export function normalizeUrl(value: string): string {
  const text = value.trim();
  if (!text) return "";
  return /^[a-z][a-z0-9+.-]*:/i.test(text) ? text : `https://${text}`;
}

/** Why the Start button is off, or "" when it can go. */
export function startProblem(url: string, employee: string): string {
  if (!employee) return "Pick who you are teaching.";
  const address = normalizeUrl(url);
  if (!address) return "Type the website where the job starts.";
  return /^https?:\/\/[^\s/]+\.[^\s/]+/i.test(address) ? "" : "Type a website address, like example.com.";
}

export type Stage = "say" | "show" | "check" | "try";
export const STAGES: { id: Stage; label: string }[] = [{ id: "say", label: "Say it" }, { id: "show", label: "Show it" }, { id: "check", label: "Check it" }, { id: "try", label: "Try it" }];

/** Where the owner is: describe the result, show it once, check the write-up, try it. */
export function stageOf(state: TeachState, saved: boolean): Stage {
  if (state.state === "recording") return "show";
  if (saved) return "try";
  return state.state === "stopped" && state.steps.some(step => step.kind !== "note") ? "check" : "say";
}

/** 65 seconds is "1:05". */
export const clock = (seconds: number): string => `${Math.floor(Math.max(0, seconds) / 60)}:${String(Math.floor(Math.max(0, seconds)) % 60).padStart(2, "0")}`;

/** One line of a text box is one check or rule. */
export const linesOf = (text: string): string[] => text.split(/\r?\n/).map(line => line.trim()).filter(Boolean);

/** The draft as it is saved: nothing empty, and not who wrote it. */
export function skillOf(draft: TeachDraft): Omit<TeachDraft, "by"> {
  const { by: _by, ...skill } = draft;
  return { ...skill, name: skill.name.trim(), when_to_use: skill.when_to_use.trim(), steps: skill.steps.map(step => step.trim()).filter(Boolean),
    inputs: skill.inputs.filter(item => item.name.trim()), checks: skill.checks.filter(Boolean), never: skill.never.filter(Boolean) };
}

/** Why Save is off, or "". */
export function saveProblem(draft: TeachDraft): string {
  const skill = skillOf(draft);
  if (!skill.name) return "Give it a name.";
  if (!skill.when_to_use) return "Say when to use it.";
  return skill.steps.length ? "" : "Keep at least one step.";
}

/** What goes with a try-out: this time's values, and that it is a try-out. */
export function tryDetails(inputs: TeachInput[], values: Record<string, string>): string {
  const given = inputs.map(item => `${item.name}: ${(values[item.name] ?? item.example).trim() || "not given, ask me"}`);
  return [...given, "This is a try-out and the owner is watching: stop and ask before anything that sends, pays, deletes or submits, and say which steps did not go as written."].join("\n");
}
