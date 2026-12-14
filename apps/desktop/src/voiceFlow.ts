/**
 * Voice notes, kept simple: tap the mic to talk, tap again to stop. The clip is turned into text by Sarvam (a speech
 * service), so the very first time Smara asks once; "don't ask again" is remembered here and can be turned back on.
 */
export const VOICE_LIMIT_S = 25;
const STORAGE_KEY = "smara.voiceAutoTranscribe";

export type VoiceStage = "idle" | "recording" | "ask" | "working" | "error";

/** 0:07 style clock for the recording timer. */
export function formatClock(seconds: number): string {
  const whole = Math.max(0, Math.floor(Number.isFinite(seconds) ? seconds : 0));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

/** True only when the owner chose "don't ask again"; anything else (including blocked storage) keeps asking. */
export function loadVoiceAuto(storage: Pick<Storage, "getItem"> | undefined): boolean {
  try { return storage?.getItem(STORAGE_KEY) === "1"; } catch { return false; }
}

export function saveVoiceAuto(storage: Pick<Storage, "setItem" | "removeItem"> | undefined, on: boolean): void {
  try { if (on) storage?.setItem(STORAGE_KEY, "1"); else storage?.removeItem(STORAGE_KEY); } catch { /* The choice still applies to this window. */ }
}

/** What happens when recording stops: send the clip for text at once, or ask first. Nothing leaves the PC before this. */
export function afterStop(auto: boolean, tooLarge: boolean): "transcribe" | "ask" | "too-large" {
  if (tooLarge) return "too-large";
  return auto ? "transcribe" : "ask";
}

/** The one line shown beside the timer. */
export function voiceHint(stage: VoiceStage, seconds: number): string {
  if (stage === "recording") return `Listening · ${formatClock(seconds)} / ${formatClock(VOICE_LIMIT_S)}`;
  if (stage === "working") return "Turning your voice into text…";
  return "";
}
