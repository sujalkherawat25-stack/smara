/** The Hire page: ready-made employees from src/smara/native_hire.py, and what the owner chose for one before hiring. */
export type HireEntry = {
  id: string; name: string; role: string; icon: string; department: string; pitch: string;
  duties: string[]; needs: string[]; first_jobs: string[]; rules: string[]; locked_rules: string[];
  can_use: string[]; tested: string[]; tested_jobs?: string[]; built_in?: boolean;
  on_team: boolean; member_id: string; member_name: string;
};
export type HireCatalog = { departments: { id: string; label: string }[]; employees: HireEntry[]; capabilities: { id: string; label: string }[] };
export type HireChoice = { name: string; keep: string[]; own: string; canUse: string[] };

export const EMPTY_CATALOG: HireCatalog = { departments: [], employees: [], capabilities: [] };

/** Who is on the team. A list fetched for the same team can be shown again at once; for another team it would be out of date. */
export const teamKey = (team: { id: string; name: string }[]): string => JSON.stringify(team.map(member => [member.id, member.name]));

/** What stands in for the list while there is nobody to show: "" once it is here. */
export function listState(catalog: HireCatalog, error: string): "" | "loading" | "failed" {
  return catalog.employees.length ? "" : error ? "failed" : "loading";
}

/** Everyone in a department ("" is all), people not yet on the team first, in the page's order otherwise. */
export function shown(catalog: HireCatalog, department: string): HireEntry[] {
  const list = catalog.employees.filter(entry => !department || entry.department === department);
  return [...list.filter(entry => !entry.on_team), ...list.filter(entry => entry.on_team)];
}

/** What the page starts with for an entry: its name, every optional rule kept, and the tools the job needs. */
export function defaultChoice(entry: HireEntry): HireChoice {
  return { name: entry.name, keep: [...entry.rules], own: "", canUse: [...entry.can_use] };
}

/** The owner's own rules: one per line, blank lines and repeats dropped. */
export function ownRules(text: string): string[] {
  const out: string[] = [];
  for (const line of text.split(/\r?\n/)) {
    const rule = line.replace(/^[-*•\s]+/, "").trim();
    if (rule && !out.includes(rule)) out.push(rule);
  }
  return out;
}

/** Empty when the choice can be hired; otherwise the reason, in the owner's words. */
export function choiceProblem(choice: HireChoice, takenNames: string[]): string {
  const name = choice.name.trim();
  if (!name) return "Give them a name.";
  if (name.length > 40) return "Keep the name under 40 characters.";
  if (takenNames.some(taken => taken.trim().toLowerCase() === name.toLowerCase())) return `There is already someone called ${name}.`;
  if (ownRules(choice.own).some(rule => rule.length > 200)) return "Keep each rule under 200 characters.";
  if (ownRules(choice.own).length > 12) return "At most 12 rules of your own.";
  return "";
}

/** The request native_hire.hire takes. */
export function hireRequest(entry: HireEntry, choice: HireChoice): Record<string, unknown> {
  return { action: "hire", template: entry.id, name: choice.name.trim(), keep_rules: choice.keep, own_rules: ownRules(choice.own), can_use: choice.canUse };
}

/** One plain line on what the employee can use, for the card and the page. */
export function canUseLine(canUse: string[] | undefined): string {
  if (!canUse) return "Can use everything Smara can (asks you first)";
  const extra = [canUse.includes("browser") && "Smara's browser", canUse.includes("screen") && "your own browser and apps", canUse.includes("video") && "video tools", canUse.includes("accounts") && "your connected apps"].filter(Boolean);
  return extra.length ? `Files and documents, ${extra.join(", ")}` : "Files and documents only";
}
