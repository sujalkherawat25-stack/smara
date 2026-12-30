import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { VOICE_LIMIT_S, afterStop, loadVoiceAuto, saveVoiceAuto, speechLanguage, voiceHint, type VoiceStage } from "./voiceFlow";

export const voiceRequest = <T,>(action: string, values: Record<string, unknown> = {}) =>
  invoke<T>("native_manage", { request: { operation: "voice", voice: { action, ...values } } });

export function speechChunks(text: string): string[] {
  // Keep returned WAV clips comfortably below the adapter's audio/IPC caps;
  // Sarvam's maximum input length is not a safe target for a whole audio clip.
  const limit = 500;
  const chunks: string[] = [];
  let rest = text.trim();
  while (rest) {
    let end = Math.min(limit, rest.length);
    if (end < rest.length) {
      const boundary = Math.max(rest.lastIndexOf("\n", end), rest.lastIndexOf(". ", end), rest.lastIndexOf(" ", end));
      if (boundary > limit / 2) end = boundary;
      if (/^[\uDC00-\uDFFF]$/.test(rest[end])) end--;
    }
    chunks.push(rest.slice(0, end).trim()); rest = rest.slice(end).trim();
  }
  return chunks;
}

/**
 * The first piece of what is said when nothing is playing: up to the end of the first sentence, so its clip is made, and the
 * voice starts, as fast as possible; the rest is made while it plays (streaming voice agents send text on a sentence at a
 * time for the same reason). Short text stays whole. Returns [first, rest].
 */
export function firstPiece(text: string): [string, string] {
  const whole = text.trim();
  if (whole.length <= 160) return [whole, ""];
  const stop = /[.!?\u0964]["')\]]?\s/g;
  for (let match = stop.exec(whole); match; match = stop.exec(whole)) {
    const end = match.index + match[0].length;
    if (end < 12) continue;
    if (end <= 200) return [whole.slice(0, end).trim(), whole.slice(end).trim()];
    break;
  }
  const comma = whole.lastIndexOf(", ", 160), space = whole.lastIndexOf(" ", 140);
  let end = comma >= 40 ? comma + 1 : space >= 40 ? space : 160;
  if (/^[\uDC00-\uDFFF]$/.test(whole[end])) end--;
  return [whole.slice(0, end).trim(), whole.slice(end).trim()];
}

type Clip = { audio: string; mime?: string };
/** Short fixed phrases ("Okay, on it.") made once, ahead of time, so they play the moment they are needed. */
const ready = new Map<string, Promise<Clip>>();
const clipKey = (text: string, language: string, voice: string) => `${voice}|${language}|${text}`;
/** Asks for a clip of `text` in `voice` now, as MP3 (a third of WAV's size, so it arrives sooner). */
function synthesize(text: string, language: string, voice: string): Promise<Clip> {
  return ready.get(clipKey(text, language, voice)) ?? voiceRequest<Clip>("synthesize", { text, language, voice, format: "mp3" });
}
/** Makes these phrases ahead of time, in this voice. A failure is forgotten, so the phrase is asked for again when said. */
export function prepareSpeech(phrases: readonly string[], voice: string): void {
  for (const text of phrases) {
    const language = speechLanguage(text), key = clipKey(text, language, voice);
    if (ready.has(key)) continue;
    const clip = voiceRequest<Clip>("synthesize", { text, language, voice, format: "mp3" });
    ready.set(key, clip);
    clip.catch(() => ready.delete(key));
  }
}

export type Speaker = {
  /** Queues more words; each piece is spoken in its own language. Ignored once ended or stopped. */
  add(text: string, language?: string): void;
  /** No more words are coming: `done` settles once the queue has been said. */
  end(): void;
  /** Silence now, and drop whatever is queued. */
  stop(): void;
  /** Hold the voice where it is (the owner may be speaking over it); `resume` goes on from there. */
  pause(): void;
  resume(): void;
  /** Settles when everything queued has been said, or on stop; rejects when a clip cannot be fetched or played. */
  readonly done: Promise<void>;
};

/**
 * Says text out loud, one Sarvam clip per piece, while more text may still be arriving (Talk speaks an answer sentence by
 * sentence as it is written). The next clip is fetched as soon as one starts playing, so there is no silent gap between
 * sentences, and a clip that cannot play stops all further speech requests. `live()` turning false stops it between and
 * during clips; `hold` receives a function that ends the clip now playing; `playing` says when sound starts and when the
 * queue runs dry.
 */
export function createSpeaker(live: () => boolean, hold: (release: (() => void) | null, audio: HTMLAudioElement | null) => void, playing?: (on: boolean) => void, voice = "ishita"): Speaker {
  const queue: { text: string; language: string }[] = [];
  let ended = false, stopped = false, sounding = false, held = false, restart: (() => void) | null = null;
  let next: Promise<Clip> | null = null, wake: (() => void) | null = null, release: (() => void) | null = null, pausing: (() => void) | null = null;
  const alive = () => !stopped && live();
  const nudge = () => { const resume = wake; wake = null; resume?.(); };
  const fetchNext = () => {
    const piece = queue.shift()!;
    next = synthesize(piece.text, piece.language, voice);
    next.catch(() => undefined);                          // a clip dropped by stop() is not an error
  };
  const done = (async () => {
    try {
      for (;;) {
        if (!alive()) return;
        if (held) { await new Promise<void>(resolve => { wake = resolve; }); continue; }
        if (!next) {
          if (!queue.length) {
            if (ended) return;
            playing?.(false);
            await new Promise<void>(resolve => { wake = resolve; });
            continue;
          }
          fetchNext();
        }
        const response = await next!;
        next = null;
        if (!alive()) return;
        const raw = Uint8Array.from(atob(response.audio), char => char.charCodeAt(0));
        const url = URL.createObjectURL(new Blob([raw], { type: response.mime || "audio/wav" }));
        const audio = new Audio(url);
        await new Promise<void>((resolve, reject) => {
          let settled = false;
          const finish = (reason?: unknown) => {
            if (settled) return;
            settled = true; sounding = false; release = null; restart = null; pausing = null; URL.revokeObjectURL(url); audio.onended = null; audio.onerror = null;
            if (reason) reject(reason); else resolve();
          };
          release = () => { audio.pause(); finish(); };
          hold(release, audio); audio.onended = () => finish();
          audio.onerror = () => finish(new Error("Audio playback is unavailable"));
          const start = () => void audio.play().then(() => {
            if (settled || held) return;
            sounding = true; playing?.(true);
            if (alive() && !next && queue.length) fetchNext();
          }).catch(reason => finish(reason));
          // While held it waits here, silent, until resume() starts it (the owner was speaking over Smara).
          restart = start; pausing = () => audio.pause();
          if (!held) start();
        });
        hold(null, null);
      }
    } finally {
      sounding = false; next = null; playing?.(false);
    }
  })();
  return {
    add(text, language) {
      if (ended || stopped) return;
      const lang = language ?? speechLanguage(text);
      // Nothing playing or on its way: the first sentence goes alone, so the voice starts sooner.
      const [first, rest] = !sounding && !next && !queue.length ? firstPiece(text) : ["", text];
      for (const chunk of [first, ...speechChunks(rest)]) if (chunk) queue.push({ text: chunk, language: lang });
      if (sounding && !next && queue.length) fetchNext();  // the next sentence is ready before this one ends
      nudge();
    },
    end() { ended = true; nudge(); },
    stop() { stopped = true; queue.length = 0; release?.(); nudge(); },
    pause() { held = true; pausing?.(); },
    resume() { if (!held) return; held = false; restart?.(); nudge(); },
    done,
  };
}

/** Plays a whole text out loud (Read aloud, the mic button's answers). See createSpeaker. */
export async function playSpeech(text: string, live: () => boolean, hold: (release: (() => void) | null, audio: HTMLAudioElement | null) => void, voice?: string): Promise<void> {
  const speaker = createSpeaker(live, hold, undefined, voice);
  speaker.add(text, speechLanguage(text));
  speaker.end();
  await speaker.done;
}

export function ReadAloud({ text, disabled = false, voice }: { text: string; disabled?: boolean; voice?: string }) {
  const [playing, setPlaying] = useState(false), [error, setError] = useState("");
  const generation = useRef(0), player = useRef<HTMLAudioElement | null>(null);
  const release = useRef<(() => void) | null>(null);
  const stop = () => { generation.current++; player.current?.pause(); release.current?.(); release.current = null; player.current = null; setPlaying(false); };
  useEffect(() => { setPlaying(false); return () => { generation.current++; player.current?.pause(); release.current?.(); }; }, [text]);
  const speak = async () => {
    if (playing) { stop(); return; }
    const chunks = speechChunks(text);
    if (!chunks.length || !window.confirm(`Read aloud sends this response to Smara's speech service (Sarvam) in ${chunks.length} speech request(s). Continue?`)) return;
    const run = ++generation.current; setPlaying(true); setError("");
    try {
      await playSpeech(text, () => generation.current === run, (done, audio) => { release.current = done; player.current = audio; }, voice);
    } catch (reason) { if (generation.current === run) setError(String(reason)); }
    finally { if (generation.current === run) { setPlaying(false); player.current = null; release.current = null; } }
  };
  return <span className="voice-read"><button type="button" className="text-button" disabled={!playing && (disabled || !text.trim())} onClick={() => void speak()}>{playing ? "Stop audio" : "Read aloud"}</button>{error && <small role="alert">{error}</small>}</span>;
}

const MicIcon = () => <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></svg>;

/** One mic button. Tap to talk, tap again to stop; the text lands in the message box for one more tap on Send. */
export default function NativeVoice({ disabled, hidden = false, instant = false, onTranscript, onAuto, onStart }: { disabled: boolean; hidden?: boolean; instant?: boolean; onTranscript: (text: string) => void; onAuto?: (on: boolean) => void; onStart?: () => void }) {
  const [stage, setStage] = useState<VoiceStage>("idle"), [clip, setClip] = useState<Blob | null>(null), [error, setError] = useState(""), [seconds, setSeconds] = useState(0);
  const recorder = useRef<MediaRecorder | null>(null), stream = useRef<MediaStream | null>(null), generation = useRef(0), timer = useRef<ReturnType<typeof setTimeout>>(), ticker = useRef<ReturnType<typeof setInterval>>();
  const release = () => { clearTimeout(timer.current); clearInterval(ticker.current); stream.current?.getTracks().forEach(track => track.stop()); stream.current = null; };
  const cancel = () => { generation.current++; if (recorder.current?.state === "recording") recorder.current.stop(); recorder.current = null; release(); setStage("idle"); setClip(null); setError(""); setSeconds(0); };
  // Ctrl+Space starts and stops talking anywhere in the window (voice mode or not), like tapping the mic.
  const shortcut = useRef<() => void>(() => undefined);
  shortcut.current = () => { if (stage === "recording" || (!disabled && !hidden && (stage === "idle" || stage === "error"))) void record(); };
  useEffect(() => {
    if (typeof window.addEventListener !== "function") return;
    const onKey = (event: KeyboardEvent) => { if (event.ctrlKey && !event.altKey && !event.metaKey && event.code === "Space" && !event.repeat) { event.preventDefault(); shortcut.current(); } };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => () => { generation.current++; if (recorder.current?.state === "recording") recorder.current.stop(); release(); }, []);
  const transcribe = async (blob: Blob, run: number, remember = false) => {
    if (remember) { saveVoiceAuto(window.localStorage, true); onAuto?.(true); }
    setStage("working"); setError("");
    try {
      const bytes = new Uint8Array(await blob.arrayBuffer()); let binary = "";
      for (let offset = 0; offset < bytes.length; offset += 8192) binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
      const result = await voiceRequest<{ transcript: string }>("transcribe", { audio: btoa(binary), mime: blob.type, language: "unknown" });
      if (generation.current === run) { onTranscript(result.transcript); setClip(null); setStage("idle"); }
    } catch (reason) { if (generation.current === run) { setError(String(reason)); setStage("error"); } }
  };
  const record = async () => {
    if (stage === "recording") { recorder.current?.stop(); return; }
    const run = ++generation.current; setError(""); setClip(null); setSeconds(0); onStart?.();
    try {
      if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") throw new Error("Microphone recording is unavailable in this window. Use smara voice transcribe for an audio file.");
      const media = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (generation.current !== run) { media.getTracks().forEach(track => track.stop()); return; }
      stream.current = media;
      const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"].find(type => MediaRecorder.isTypeSupported(type));
      if (!mime) { media.getTracks().forEach(track => track.stop()); throw new Error("This window has no supported audio recording format"); }
      const instance = new MediaRecorder(media, { mimeType: mime, audioBitsPerSecond: 64000 }); recorder.current = instance;
      const parts: BlobPart[] = []; let size = 0;
      instance.ondataavailable = event => { size += event.data.size; parts.push(event.data); if (size > 2 * 1024 * 1024 && instance.state === "recording") instance.stop(); };
      instance.onerror = () => { if (generation.current === run) { cancel(); setError("Microphone recording failed. Nothing was uploaded."); setStage("error"); } };
      instance.onstop = () => {
        release();
        if (generation.current !== run) return;
        const next = afterStop(instant || loadVoiceAuto(window.localStorage), size > 2 * 1024 * 1024);
        if (next === "too-large") { setStage("error"); setError("Recording is too large. Record a shorter clip."); return; }
        const blob = new Blob(parts, { type: mime }); setClip(blob);
        if (next === "transcribe") void transcribe(blob, run); else setStage("ask");
      };
      instance.start(250); setStage("recording");
      ticker.current = setInterval(() => setSeconds(value => value + 1), 1000);
      timer.current = setTimeout(() => { if (instance.state === "recording") instance.stop(); }, VOICE_LIMIT_S * 1000);
    } catch (reason) {
      if (generation.current === run) { release(); recorder.current = null; setStage("error"); setError(String(reason)); }
    }
  };
  const run = generation.current;
  return <div className="voice-input" data-stage={stage} hidden={hidden && stage === "idle"}>
    <button type="button" className="mic-button" disabled={stage !== "recording" && (disabled || stage === "working" || stage === "ask")} onClick={() => void record()} aria-label={stage === "recording" ? "Stop and use this recording" : "Record voice"} title={stage === "recording" ? "Tap to stop (Ctrl+Space)" : instant ? "Tap to talk (Ctrl+Space). It sends when you stop." : "Tap to talk (Ctrl+Space). Nothing is sent until you stop."}>{stage === "recording" ? <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2.5" fill="currentColor" /></svg> : <MicIcon />}</button>
    {(stage === "recording" || stage === "working") && <div className="voice-bar" role="status"><span className="voice-dot" aria-hidden="true" /><span className="voice-hint">{voiceHint(stage, seconds)}</span>{stage === "recording" && <button type="button" className="voice-cancel" aria-label="Cancel recording" onClick={cancel}>Cancel</button>}</div>}
    {stage === "ask" && clip && <div className="voice-review" role="dialog" aria-label="Turn this recording into text">
      <p>Your recording is sent only now, after you stopped. It goes to Smara and its speech service (Sarvam) to be turned into text, and is not kept. You can read the text before sending your message.</p>
      <div className="voice-review-actions">
        <button type="button" className="primary-chip" disabled={disabled} onClick={() => void transcribe(clip, run)}>Turn into text</button>
        <button type="button" disabled={disabled} onClick={() => void transcribe(clip, run, true)}>Turn into text, and don't ask again</button>
        <button type="button" onClick={cancel}>Discard</button>
      </div>
    </div>}
    {stage === "error" && <div className="voice-error" role="alert"><span>{error}</span>{clip && <button type="button" onClick={() => void transcribe(clip, run)}>Try again</button>}<button type="button" aria-label="Dismiss" onClick={cancel}>Dismiss</button></div>}
  </div>;
}
