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

/**
 * Voice mode (Desktop 0.2.58): talk, it sends; Smara answers out loud. Turning it on is the consent for both the clip and the
 * spoken reply, so nothing asks again while it is on. It is remembered on this PC and is off until the person turns it on.
 */
const MODE_KEY = "smara.voiceMode";
export const SPOKEN_LIMIT = 320;

export function loadVoiceMode(storage: Pick<Storage, "getItem"> | undefined): boolean {
  try { return storage?.getItem(MODE_KEY) === "1"; } catch { return false; }
}

export function saveVoiceMode(storage: Pick<Storage, "setItem" | "removeItem"> | undefined, on: boolean): void {
  try { if (on) storage?.setItem(MODE_KEY, "1"); else storage?.removeItem(MODE_KEY); } catch { /* still applies to this window */ }
}

/** Hindi voice when the reply is written in Devanagari; otherwise the Indian English voice, which also reads Hinglish. */
export function speechLanguage(text: string): "hi-IN" | "en-IN" {
  const letters = text.match(/[A-Za-z\u0900-\u097F]/g) ?? [];
  const hindi = letters.filter(char => /[\u0900-\u097F]/.test(char)).length;
  return letters.length && hindi / letters.length > 0.3 ? "hi-IN" : "en-IN";
}

/**
 * What is spoken: the start of the reply as a person would say it. Code, links, tables and Markdown marks are left out, and it
 * stops at a sentence end near SPOKEN_LIMIT characters. The full reply stays on screen.
 */
export function spokenSummary(text: string, limit = SPOKEN_LIMIT): string {
  const plain = text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/https?:\/\/\S+/g, "")
    .replace(/^\s*\|.*\|\s*$/gm, "")
    .replace(/^\s{0,3}(#{1,6}|[-*•]|\d+[.)])\s+/gm, "")
    .replace(/[*_~>#]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
  if (plain.length <= limit) return plain;
  const cut = plain.slice(0, limit);
  const end = Math.max(cut.lastIndexOf(". "), cut.lastIndexOf("? "), cut.lastIndexOf("! "), cut.lastIndexOf("। "));
  if (end > limit / 3) return cut.slice(0, end + 1).trim();
  const space = cut.lastIndexOf(" ");
  return (space > limit / 2 ? cut.slice(0, space) : cut).trim() + "…";
}

/** The newest reply after the person's last message, or "" while there is none (only tool steps so far). */
export function lastReply(items: ReadonlyArray<{ kind: string; text?: string }>): string {
  for (let index = items.length - 1; index >= 0; index--) {
    const item = items[index];
    if (item.kind === "user") return "";
    if (item.kind === "assistant" && item.text?.trim()) return item.text;
  }
  return "";
}
