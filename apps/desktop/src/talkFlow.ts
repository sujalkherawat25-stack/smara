/**
 * Talk with Smara: a hands-free conversation. Smara listens, notices when you stop speaking, sends what you said, says the
 * answer out loud and listens again. The microphone is open only while the screen says "Listening"; nothing is recorded
 * while Smara thinks or speaks, so its own voice never comes back as a message. Approvals are never given by voice: a
 * misheard "haan" must not send money or mail, so Smara says what it needs and the owner taps.
 */

export type TalkStage = "consent" | "listening" | "hearing" | "transcribing" | "thinking" | "approval" | "speaking" | "paused" | "error";

/** Longest single turn. Sarvam's quick speech-to-text takes about 30 seconds of audio at once. */
export const TALK_TURN_LIMIT_MS = 25_000;
/** With no speech for this long, the mic closes and the screen says "Tap to talk", so an open mic never sends office chatter. */
export const TALK_IDLE_MS = 12_000;
/** A pause this long after speech ends the turn. Shorter cuts people off mid-thought; longer feels slow. */
export const TALK_END_SILENCE_MS = 1_100;
const CALIBRATE_MS = 300;
const MIN_SPEECH_MS = 180;

const CONSENT_KEY = "smara.talkConsent";

export function loadTalkConsent(storage: Pick<Storage, "getItem"> | undefined): boolean {
  try { return storage?.getItem(CONSENT_KEY) === "1"; } catch { return false; }
}

export function saveTalkConsent(storage: Pick<Storage, "setItem" | "removeItem"> | undefined, on: boolean): void {
  try { if (on) storage?.setItem(CONSENT_KEY, "1"); else storage?.removeItem(CONSENT_KEY); } catch { /* still applies to this window */ }
}

/** Root-mean-square loudness of one block of microphone samples (-1..1), 0 for an empty block. */
export function rmsLevel(samples: ArrayLike<number>): number {
  if (!samples.length) return 0;
  let sum = 0;
  for (let index = 0; index < samples.length; index++) { const value = samples[index]; sum += value * value; }
  return Math.sqrt(sum / samples.length);
}

export type EndpointSignal = "waiting" | "speaking" | "end" | "limit" | "idle";

/**
 * Decides, from a stream of loudness readings, when the person has started and finished speaking. The first 300 ms set the
 * room's own noise level, so a fan or a shop street does not count as speech. Speech must last 180 ms before it counts.
 * "end" = they stopped; "limit" = 25 seconds reached; "idle" = nobody spoke for 12 seconds.
 */
export function createEndpointer(options: { endSilenceMs?: number; limitMs?: number; idleMs?: number } = {}) {
  const endSilence = options.endSilenceMs ?? TALK_END_SILENCE_MS, limit = options.limitMs ?? TALK_TURN_LIMIT_MS, idle = options.idleMs ?? TALK_IDLE_MS;
  let started: number | null = null, last: number | null = null, threshold = 0.02, calibrated = false;
  let speechMs = 0, heard = false, quietSince: number | null = null;
  const floor: number[] = [];
  return {
    get heard() { return heard; },
    get threshold() { return threshold; },
    push(level: number, now: number): EndpointSignal {
      const value = Number.isFinite(level) ? Math.max(0, level) : 0;
      if (started === null) started = now;
      const step = last === null ? 0 : Math.min(100, Math.max(0, now - last));
      last = now;
      const elapsed = now - started;
      if (!calibrated) {
        if (elapsed < CALIBRATE_MS) { floor.push(value); return "waiting"; }
        // The quiet end of what was heard: someone who starts talking at once must not raise the bar above their own voice.
        const sorted = [...floor].sort((a, b) => a - b);
        const base = Math.min(0.03, sorted.length ? sorted[Math.floor(sorted.length * 0.2)] : 0.005);
        threshold = Math.min(0.12, Math.max(0.015, base * 3 + 0.008));
        calibrated = true;
      }
      if (!heard) {
        if (value > threshold) speechMs += step; else speechMs = Math.max(0, speechMs - step / 2);
        if (speechMs >= MIN_SPEECH_MS) { heard = true; quietSince = null; return "speaking"; }
        return elapsed >= idle ? "idle" : "waiting";
      }
      if (elapsed >= limit) return "limit";
      if (value < threshold * 0.75) {
        quietSince ??= now;
        if (now - quietSince >= endSilence) return "end";
      } else quietSince = null;
      return "speaking";
    },
  };
}

/** The big line under the circle, in plain words. */
export function talkLabel(stage: TalkStage, agent = "Smara"): string {
  switch (stage) {
    case "consent": return "Talk with " + agent;
    case "listening": return "Listening… go ahead";
    case "hearing": return "Listening…";
    case "transcribing": return "Got it…";
    case "thinking": return agent + " is working on it…";
    case "approval": return agent + " needs your OK";
    case "speaking": return agent + " is speaking";
    case "paused": return "Tap the circle to talk";
    case "error": return "Something went wrong";
  }
}

/** The small line under it: what a tap on the circle does now. */
export function talkHint(stage: TalkStage): string {
  switch (stage) {
    case "listening": case "hearing": return "Stop talking and it sends by itself. Tap to send now.";
    case "speaking": return "Tap to interrupt and talk.";
    case "thinking": case "transcribing": return "You can keep watching, or tap Stop.";
    case "approval": return "Read it and tap a button. Approvals are never given by voice.";
    case "paused": return "Space also works. Esc ends the talk.";
    default: return "";
  }
}

/** What Smara says out loud when it waits for an approval: the card's own question, without the detail. */
export function spokenApproval(title: string, agent = "Smara"): string {
  const question = title.replace(/\s+/g, " ").trim().slice(0, 200);
  if (!question) return `${agent} needs your OK on the screen.`;
  return `I need your OK. ${question} Please check the screen and tap.`;
}

const squash = (text: string) => text.replace(/\s+/g, " ").trim().toLowerCase();

/**
 * "seen": the spoken message is in the chat; "answered": and the reply to it has finished. The message is found by its words
 * among the chat lines that were not there when it was sent, so saying "okay" twice never replays the first answer.
 */
export function talkProgress(items: ReadonlyArray<{ id?: string; kind: string; text?: string }>, sent: string, busy: boolean, before: ReadonlySet<string> = new Set()): "pending" | "seen" | "answered" {
  const words = squash(sent).slice(0, 80);
  if (!words) return "pending";
  let own = -1;
  for (let index = items.length - 1; index >= 0; index--) {
    const item = items[index];
    if (item.kind !== "user" || (item.id !== undefined && before.has(item.id))) continue;
    if (squash(item.text ?? "").includes(words)) { own = index; break; }
  }
  if (own < 0) return "pending";
  const replied = items.slice(own + 1).some(item => item.kind === "assistant" && item.text?.trim());
  return !busy && replied ? "answered" : "seen";
}

/** The chat lines already there when a message is sent. */
export function knownIds(items: ReadonlyArray<{ id?: string }>): Set<string> {
  return new Set(items.flatMap(item => item.id === undefined ? [] : [item.id]));
}
