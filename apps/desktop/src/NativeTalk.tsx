import { useEffect, useRef, useState, type ReactNode } from "react";
import { playSpeech, voiceRequest } from "./NativeVoice";
import { lastReply, spokenSummary } from "./voiceFlow";
import { createEndpointer, knownIds, loadTalkConsent, rmsLevel, saveTalkConsent, spokenApproval, talkHint, talkLabel, talkProgress, type TalkStage } from "./talkFlow";

type TalkItem = { id?: string; kind: string; text?: string };

const MAX_CLIP = 2 * 1024 * 1024;

/**
 * Talk with Smara: a full-window, hands-free conversation in the open chat. Everything said and answered also stays in the
 * chat, so closing this view loses nothing.
 */
export default function NativeTalk({ agentName, items, busy, approval, approvalTitle, onSend, onStop, onClose }: {
  agentName: string;
  items: ReadonlyArray<TalkItem>;
  busy: boolean;
  /** The approval card the chat shows now, rendered here as it is, or null. */
  approval: ReactNode | null;
  /** That card's question, said out loud once. */
  approvalTitle: string;
  onSend: (text: string) => void;
  onStop: () => void;
  onClose: () => void;
}) {
  const [stage, setStage] = useState<TalkStage>(() => loadTalkConsent(typeof window === "undefined" ? undefined : window.localStorage) ? (busy ? "thinking" : "listening") : "consent");
  const [level, setLevel] = useState(0), [heard, setHeard] = useState(""), [reply, setReply] = useState(""), [note, setNote] = useState(""), [error, setError] = useState("");
  const generation = useRef(0), stageRef = useRef(stage);
  const stream = useRef<MediaStream | null>(null), recorder = useRef<MediaRecorder | null>(null), context = useRef<AudioContext | null>(null);
  const ticker = useRef<ReturnType<typeof setInterval>>(), finishRef = useRef<(send: boolean) => void>(() => undefined);
  const speakRun = useRef(0), speakStop = useRef<(() => void) | null>(null);
  const sent = useRef(""), before = useRef<Set<string>>(new Set()), itemsRef = useRef(items), seenIdleSince = useRef<number | null>(null), sentAt = useRef(0), saidApproval = useRef("");
  const move = (next: TalkStage) => { stageRef.current = next; setStage(next); };

  const closeMic = () => {
    clearInterval(ticker.current);
    stream.current?.getTracks().forEach(track => track.stop()); stream.current = null;
    void context.current?.close().catch(() => undefined); context.current = null;
    setLevel(0);
  };
  const stopSpeaking = () => { speakRun.current++; speakStop.current?.(); speakStop.current = null; };

  const speak = (text: string, then: () => void) => {
    if (!text.trim()) { then(); return; }
    const run = ++speakRun.current; move("speaking");
    void playSpeech(text, () => speakRun.current === run, done => { speakStop.current = done; })
      .then(() => { if (speakRun.current === run) { speakStop.current = null; then(); } })
      .catch(reason => { if (speakRun.current === run) { speakStop.current = null; setError("Could not play the answer: " + String(reason)); move("error"); } });
  };

  const transcribe = async (blob: Blob, run: number) => {
    move("transcribing");
    try {
      const bytes = new Uint8Array(await blob.arrayBuffer()); let binary = "";
      for (let offset = 0; offset < bytes.length; offset += 8192) binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
      const result = await voiceRequest<{ transcript: string }>("transcribe", { audio: btoa(binary), mime: blob.type.split(";")[0], language: "unknown" });
      if (generation.current !== run) return;
      const text = (result.transcript ?? "").trim();
      if (!text) { setNote("I didn't catch that. Say it again?"); void listen(); return; }
      setHeard(text); setReply(""); setNote("");
      sent.current = text; before.current = knownIds(itemsRef.current); sentAt.current = Date.now(); seenIdleSince.current = null; saidApproval.current = "";
      move("thinking");
      onSend(text);
    } catch (reason) {
      if (generation.current === run) { setError(String(reason)); move("error"); }
    }
  };

  const listen = async () => {
    const run = ++generation.current;
    closeMic(); setError("");
    move("listening");
    try {
      if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") throw new Error("This window cannot use the microphone.");
      const media = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      if (generation.current !== run) { media.getTracks().forEach(track => track.stop()); return; }
      stream.current = media;
      const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"].find(type => MediaRecorder.isTypeSupported(type));
      if (!mime) throw new Error("This window has no supported audio recording format.");
      const audio = new AudioContext(); context.current = audio;
      const analyser = audio.createAnalyser(); analyser.fftSize = 1024;
      audio.createMediaStreamSource(media).connect(analyser);
      const samples = new Float32Array(analyser.fftSize);
      const instance = new MediaRecorder(media, { mimeType: mime, audioBitsPerSecond: 48000 }); recorder.current = instance;
      const parts: BlobPart[] = []; let size = 0, send = false;
      instance.ondataavailable = event => { size += event.data.size; parts.push(event.data); if (size > MAX_CLIP && instance.state === "recording") { send = true; instance.stop(); } };
      instance.onerror = () => { if (generation.current === run) { closeMic(); setError("The microphone stopped. Nothing was sent."); move("error"); } };
      instance.onstop = () => {
        closeMic();
        if (generation.current !== run) return;
        if (!send) { move("paused"); return; }
        void transcribe(new Blob(parts, { type: mime }), run);
      };
      finishRef.current = (yes: boolean) => { if (instance.state !== "recording") return; send = yes; clearInterval(ticker.current); instance.stop(); };
      const endpoint = createEndpointer();
      let smooth = 0;
      instance.start(250);
      ticker.current = setInterval(() => {
        analyser.getFloatTimeDomainData(samples);
        const loud = rmsLevel(samples);
        smooth = smooth * 0.6 + loud * 0.4; setLevel(Math.min(1, smooth * 8));
        const signal = endpoint.push(loud, performance.now());
        if (signal === "speaking" && stageRef.current === "listening") move("hearing");
        if (signal === "end" || signal === "limit") finishRef.current(true);
        if (signal === "idle") finishRef.current(false);
      }, 50);
    } catch (reason) {
      if (generation.current === run) { closeMic(); setError(String(reason)); move("error"); }
    }
  };

  // The circle: one tap does the obvious thing for what is happening now.
  const tap = () => {
    const now = stageRef.current;
    if (now === "listening") { finishRef.current(false); return; }
    if (now === "hearing") { finishRef.current(true); return; }
    if (now === "speaking") { stopSpeaking(); if (approvalRef.current) move("approval"); else void listen(); return; }
    if (now === "paused" || now === "error") void listen();
  };
  const tapRef = useRef(tap); tapRef.current = tap;
  const approvalRef = useRef(approval); approvalRef.current = approval;
  itemsRef.current = items;
  const closeRef = useRef(onClose); closeRef.current = onClose;

  // Start, and everything off when the view closes.
  useEffect(() => {
    if (stageRef.current === "listening") void listen();
    return () => { generation.current++; if (recorder.current?.state === "recording") recorder.current.stop(); closeMic(); stopSpeaking(); };
  }, []);

  // Space taps the circle, Esc ends the talk; typing into a card's question box is left alone.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const field = (event.target as HTMLElement | null)?.closest?.("input, textarea, select, [contenteditable='true']");
      if (event.key === "Escape") { event.preventDefault(); closeRef.current(); return; }
      if (!field && event.code === "Space" && !event.repeat) { event.preventDefault(); tapRef.current(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Follow the chat: an approval is said and shown; a finished answer is spoken, then Smara listens again.
  useEffect(() => {
    const now = stageRef.current;
    if (approval && (now === "listening" || now === "paused")) {     // a running job asks while nobody is speaking: stop listening and show it
      generation.current++; if (recorder.current?.state === "recording") recorder.current.stop(); closeMic(); move("thinking"); return;
    }
    if (now !== "thinking" && now !== "approval") return;
    if (approval) {
      if (now !== "approval") move("approval");
      if (saidApproval.current !== approvalTitle) { saidApproval.current = approvalTitle; speak(spokenApproval(approvalTitle, agentName), () => move("approval")); }
      return;
    }
    if (now === "approval") move("thinking");
    if (!sent.current) { if (!busy) void listen(); return; }      // opened while another job ran: wait for it, then listen
    const progress = talkProgress(items, sent.current, busy, before.current);
    if (progress === "answered") {
      const text = spokenSummary(lastReply(items));
      sent.current = ""; setReply(text);
      speak(text, () => void listen());
      return;
    }
    if (progress === "seen" && !busy) {                         // finished with no words to say (only steps)
      seenIdleSince.current ??= Date.now();
      const wait = setTimeout(() => { if (stageRef.current === "thinking" && sent.current) { sent.current = ""; setNote("Done. The details are in the chat."); void listen(); } }, 3000);
      return () => clearTimeout(wait);
    }
    seenIdleSince.current = null;
    if (progress === "pending" && !busy) {
      const wait = setTimeout(() => { if (stageRef.current === "thinking" && sent.current && talkProgress(items, sent.current, busy, before.current) === "pending") { setError("Smara could not take that message right now. Tap to try again."); sent.current = ""; move("error"); } }, Math.max(0, 8000 - (Date.now() - sentAt.current)));
      return () => clearTimeout(wait);
    }
  }, [items, busy, approval, approvalTitle, stage]);

  const start = () => { saveTalkConsent(window.localStorage, true); if (busy) move("thinking"); else void listen(); };
  const scale = stage === "hearing" || stage === "listening" ? 1 + level * 0.35 : 1;

  return <div className="talk-view" role="dialog" aria-modal="true" aria-label={"Talk with " + agentName} data-stage={stage}>
    <div className="talk-top"><span className="talk-title">Talk with {agentName}</span><button type="button" className="talk-close" onClick={onClose}>End talk</button></div>
    {stage === "consent" ? <div className="talk-consent">
      <h2>Talk with {agentName}, hands-free</h2>
      <p>Speak normally, in Hindi, English or both. When you stop, {agentName} sends it, works on it, and answers out loud. Then it listens again.</p>
      <ul>
        <li>The microphone is on only while the screen says <b>Listening</b>.</li>
        <li>Your voice goes to Smara's speech service (Sarvam) to become text, and answers come back as speech. Recordings are not kept.</li>
        <li>Anything that sends, pays, posts or deletes still waits for your tap. Voice never approves.</li>
      </ul>
      <div className="talk-actions"><button type="button" className="primary" onClick={start}>Start talking</button><button type="button" onClick={onClose}>Not now</button></div>
    </div> : <>
      <div className="talk-stage">
        <button type="button" className="talk-orb" aria-label={talkHint(stage) || talkLabel(stage, agentName)} disabled={stage === "thinking" || stage === "transcribing" || stage === "approval"} onClick={tap} style={{ transform: `scale(${scale.toFixed(3)})` }}>
          <span className="talk-orb-core" aria-hidden="true" />
        </button>
        <p className="talk-label" role="status" aria-live="polite">{talkLabel(stage, agentName)}</p>
        <p className="talk-hint">{error || note || talkHint(stage)}</p>
        {(stage === "thinking" || stage === "transcribing") && busy && <button type="button" className="talk-stop" onClick={onStop}>Stop</button>}
      </div>
      {approval && <div className="talk-approval">{approval}</div>}
      <div className="talk-captions" aria-live="polite">
        {heard && <p className="talk-you"><span>You</span>{heard}</p>}
        {reply && <p className="talk-smara"><span>{agentName}</span>{reply}</p>}
      </div>
    </>}
  </div>;
}
