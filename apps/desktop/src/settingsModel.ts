/** Pure helpers for the Models settings. */
/** Blank context window means "use the default"; anything else must be a whole number of tokens. */
export function modelPayload(model: Record<string, unknown>) {
  const { context_window, ...rest } = model;
  const value = String(context_window ?? "").trim();
  return value ? { ...rest, context_window: Number(value) } : rest;
}
/** A model needs a profile ID; people type a display name, so derive one when it is left blank. */
export function profileId(label: string, existing: string[]): string {
  const base = label.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "model";
  let id = base, n = 2;
  while (existing.includes(id)) id = `${base}_${n++}`;
  return id;
}
/** Which sites Smara may browse: "*" means any public website; otherwise the exact list. */
export const ANY_SITE = "*";
export function browsesAnySite(origins: string): boolean {
  return origins.split(/\s+/).includes(ANY_SITE);
}

/** Your own API key (BYOK) works only with a long-context model. Must agree with BYOK_MIN_CONTEXT in native_management.py. */
export const BYOK_MIN_CONTEXT = 1_000_000;
export const BYOK_RULE = "Your own API key works only with a model that reads at least 1,000,000 tokens. Enter the model's real context window (1000000 or more).";
export function longContext(value: unknown): boolean {
  const tokens = Number(String(value ?? "").trim() || 0);
  return Number.isFinite(tokens) && tokens >= BYOK_MIN_CONTEXT;
}
/** Smara's own model, installed at sign-in: it uses the Smara account, not a key of the owner's. */
export function isSmaraModel(profile: { id: string; provider?: string }): boolean {
  return profile.id === "smara" && profile.provider === "smara";
}
