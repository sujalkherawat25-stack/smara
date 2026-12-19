/**
 * The simple view keeps the developer controls, the Terminal and the model picker, out of the way. Someone who only uses
 * Smara's own model has no use for either; someone who added their own model keeps them. Either can be changed in Settings.
 */
const STORAGE_KEY = "smara.advancedControls";

type Profile = { id: string; provider?: string };

/** The owner's saved choice, or null when they have not made one. */
export function loadAdvanced(storage: Pick<Storage, "getItem"> | undefined): boolean | null {
  try { const value = storage?.getItem(STORAGE_KEY); return value === "1" ? true : value === "0" ? false : null; } catch { return null; }
}

export function saveAdvanced(storage: Pick<Storage, "setItem"> | undefined, shown: boolean): void {
  try { storage?.setItem(STORAGE_KEY, shown ? "1" : "0"); } catch { /* The choice still applies to this window. */ }
}

export function showAdvanced(choice: boolean | null, profiles: readonly Profile[]): boolean {
  return choice ?? profiles.some(profile => !(profile.id === "smara" && profile.provider === "smara"));
}

/** The model picker also shows in the simple view when no usable model is selected, so the owner is never stuck. */
export function showModelPicker(advanced: boolean, selected: string, profiles: readonly Profile[]): boolean {
  return advanced || (profiles.length > 0 && !profiles.some(profile => profile.id === selected));
}
