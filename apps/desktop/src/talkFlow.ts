/**
 * Talk with Smara: a hands-free conversation. Smara listens, notices when you stop speaking, sends what you said, says the
 * answer out loud and listens again. While it works it keeps listening, so you can add to the job or change it mid-way
 * (the words reach the running job, as a typed message does), and now and then it says what it is doing. The microphone
 * is open only while the screen says it is listening, and never while Smara speaks, so its own voice never comes back as a
 * message. Approvals are never given by voice: a misheard "haan" must not send money or mail, so Smara says what it needs
 * and the owner taps.
 */

export type TalkStage = "consent" | "listening" | "hearing" | "transcribing" | "thinking" | "approval" | "speaking" | "paused" | "error";

/** Longest single turn. Sarvam's quick speech-to-text takes about 30 seconds of audio at once. */
export const TALK_TURN_LIMIT_MS = 25_000;
/** With no speech for this long, the mic closes and the screen says "Tap to talk", so an open mic never sends office chatter. */
export const TALK_IDLE_MS = 12_000;
/** A pause this long after speech ends the turn. Shorter cuts people off mid-thought; longer feels slow. */
export const TALK_END_SILENCE_MS = 700;
/** While Smara works with nothing said yet, a short "on it" once it starts on steps (or after this long), so silence never
 * reads as "it did not hear me". */
export const TALK_ACK_AFTER_MS = 3000;
/** At most one spoken progress line in this long, and only when Smara has started a new kind of step since the last one. */
export const TALK_PROGRESS_EVERY_MS = 25_000;
export const TALK_ACKS = ["Okay, on it.", "Sure, one moment."] as const;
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
    case "thinking": return agent + " is working on it… you can talk";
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
    case "thinking": return "Say more any time: it is added to the job. Tap Stop to end the job.";
    case "transcribing": return "You can keep watching, or tap Stop.";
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
  const own = ownMessage(items, sent, before);
  if (own < 0 && (squash(sent) || !items.some(item => item.id !== undefined && !before.has(item.id)))) return "pending";
  const replied = items.slice(own + 1).some(item => item.kind === "assistant" && item.text?.trim());
  return !busy && replied ? "answered" : "seen";
}

/**
 * Where the spoken message sits in the chat, or -1 while it is not there yet. With no words (a job Smara started on its own,
 * like reading a teammate's report), the line just before the first new one, so every reply after it is said.
 */
function ownMessage(items: ReadonlyArray<{ id?: string; kind: string; text?: string }>, sent: string, before: ReadonlySet<string>): number {
  const words = squash(sent).slice(0, 80);
  if (!words) {
    const first = items.findIndex(item => item.id !== undefined && !before.has(item.id));
    return first < 0 ? -1 : first - 1;
  }
  for (let index = items.length - 1; index >= 0; index--) {
    const item = items[index];
    if (item.kind !== "user" || (item.id !== undefined && before.has(item.id))) continue;
    if (squash(item.text ?? "").includes(words)) return index;
  }
  return -1;
}

/** How much of the answer has been said: which reply, up to where in its text, and how many spoken characters. */
export type Said = { id: string; upto: number; chars: number };
export const NOTHING_SAID: Said = { id: "", upto: 0, chars: 0 };

/**
 * Where the reply can be cut now without breaking what is said: after the last line end or sentence end that has more text
 * after it. Not inside an open code block, not inside a table row, not after a list number ("1."), and not before a lower-case
 * word or a number ("e.g. this", "Rs. 500"), which are not sentence ends.
 */
function sayableEnd(text: string, from: number): number {
  let limit = text.length;
  const fences = text.slice(from).split("```").length - 1;
  if (fences % 2) limit = text.lastIndexOf("```");
  for (let index = limit; index > from; index--) {
    const char = text[index - 1];
    if (char === "\n") return index;
    if (!/[.?!\u0964]/.test(char) || !/\s/.test(text[index] ?? "")) continue;
    const after = text.slice(index).match(/^\s+(\S)/);
    if (!after || /[a-z0-9]/.test(after[1])) continue;
    const line = text.slice(text.lastIndexOf("\n", index - 1) + 1, index - 1);
    if (/^\s*\|/.test(line) || /^\s*\d*$/.test(line)) continue;
    return index;
  }
  return from;
}

/**
 * The next words Talk can say while the answer is still being written, so the first sentence is heard while the rest is
 * typed: the finished sentences of the newest reply to the spoken message that have not been said yet. `final` (the turn is
 * over) also says the last unfinished part. A newer reply takes over from an older one, whose leftover words are not said.
 * Each reply is said up to `limit` characters; the rest stays on screen. `clean` turns Markdown into what a person would say.
 */
export function nextSpeech(items: ReadonlyArray<{ id?: string; kind: string; text?: string }>, sent: string, before: ReadonlySet<string>, said: Said, final: boolean, clean: (raw: string, limit: number) => string, limit = 320): { text: string; said: Said } {
  const own = ownMessage(items, sent, before);
  const found = own >= 0 || (!squash(sent) && items.some(item => item.id !== undefined && !before.has(item.id)));
  let at = -1;
  for (let index = items.length - 1; index > own && found; index--) {
    if (items[index].kind === "assistant" && items[index].text?.trim()) { at = index; break; }
  }
  if (at < 0) return { text: "", said };
  const raw = items[at].text ?? "", id = items[at].id ?? `#${at}`;
  const now = said.id === id ? said : { id, upto: 0, chars: 0 };
  if (now.chars >= limit || now.upto >= raw.length) return { text: "", said: now };
  const written = final || at < items.length - 1;              // anything after it means this reply is complete
  const end = written ? raw.length : sayableEnd(raw, now.upto);
  if (end <= now.upto) return { text: "", said: now };
  const piece = raw.slice(now.upto, end), room = limit - now.chars;
  const whole = clean(piece, Number.MAX_SAFE_INTEGER);
  if (whole.length <= room) return { text: whole, said: { id, upto: end, chars: now.chars + whole.length } };
  return { text: room >= 40 ? clean(piece, room) : "", said: { id, upto: end, chars: limit } };
}

/** The chat lines already there when a message is sent. */
export function knownIds(items: ReadonlyArray<{ id?: string }>): Set<string> {
  return new Set(items.flatMap(item => item.id === undefined ? [] : [item.id]));
}

type StepItem = { id?: string; kind: string; text?: string; tool?: string; status?: string };
const SPEECH_KINDS = new Set(["user", "assistant", "separator", "reasoning", "contextCompaction"]);

/** The newest step (a tool, a command, a look at the screen) that was not in the chat when the message was sent. */
export function latestStep(items: ReadonlyArray<StepItem>, before: ReadonlySet<string>): StepItem | null {
  for (let index = items.length - 1; index >= 0; index--) {
    const item = items[index];
    if (item.id !== undefined && before.has(item.id)) return null;
    if (!SPEECH_KINDS.has(item.kind)) return item;
  }
  return null;
}

/** What a kind of step is, as a person would say it. Steps of one kind (three file reads) count as one. */
const STEP_WORDS: Array<[RegExp, string]> = [
  [/^team_delegate$/, "handing the job over"], [/^team_|^job_plan$/, "sorting out the team"], [/^web_|^search|^fetch/, "looking it up online"],
  [/^browser_|^browse/, "working in the browser"], [/^computer_|^screen/, "working in your apps"], [/^table_|^sheet|xlsx/, "working out the figures"],
  [/^doc_|^pdf_|^file/, "going through the files"], [/^crm_|^client/, "updating the client book"], [/^export_/, "on the export papers"],
  [/^odoo_/, "working in Odoo"], [/^zoho_/, "working in Zoho"], [/^mail_|^email_|^gmail/, "on the email"], [/^video_/, "making the video"],
  [/^memory_|^remember/, "checking what I know"], [/^skill_/, "following the steps you taught me"],
];
export function stepKind(step: StepItem | null): string {
  if (!step) return "";
  if (step.kind === "commandExecution") return "running a step on your PC";
  if (step.kind === "imageView") return "looking at the screen";
  if (step.kind === "webSearch") return "looking it up online";
  const tool = (step.tool ?? "").toLowerCase();
  for (const [pattern, words] of STEP_WORDS) if (pattern.test(tool)) return words;
  return "working through the steps";
}

/** One short spoken line on what Smara is doing now: "Still on it. I'm working out the figures." */
export function progressLine(kind: string): string {
  return kind ? `Still on it. I'm ${kind}.` : "Still on it.";
}

/**
 * Whether to say something while Smara works with nothing else to say: "ack" once, soon after the message (when it starts
 * on steps, or after TALK_ACK_AFTER_MS), then "progress" now and then, when a new kind of step has started. Never while
 * the owner is speaking or words of the answer are being said.
 */
export function workingSpeech(state: { sinceSent: number; sinceSpoke: number; acked: boolean; saidAnything: boolean; step: string; lastStep: string }): "ack" | "progress" | "" {
  if (!state.acked && !state.saidAnything && (state.step || state.sinceSent >= TALK_ACK_AFTER_MS)) return "ack";
  if (state.step && state.step !== state.lastStep && state.sinceSpoke >= TALK_PROGRESS_EVERY_MS) return "progress";
  return "";
}
