import { useEffect, useRef, useState, type ReactNode } from "react";
import { createSpeaker, voiceRequest, type Speaker } from "./NativeVoice";
import { SPOKEN_LIMIT, spokenSummary } from "./voiceFlow";
import { NOTHING_SAID, createEndpointer, knownIds, loadTalkConsent, nextSpeech, rmsLevel, saveTalkConsent, spokenApproval, talkHint, talkLabel, talkProgress, type Said, type TalkStage } from "./talkFlow";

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
  const speakRun = useRef(0), speaker = useRef<Speaker | null>(null), sounding = useRef(false);
  const sent = useRef(""), before = useRef<Set<string>>(new Set()), itemsRef = useRef(items), seenIdleSince = useRef<number | null>(null), sentAt = useRef(0), saidApproval = useRef("");
  // How much of this answer has been said, and whether a tap quieted the rest of it.
  const said = useRef<Said>(NOTHING_SAID), quiet = useRef(false);
  const busyRef = useRef(busy); busyRef.current = busy;
  const move = (next: TalkStage) => { stageRef.current = next; setStage(next); };

  const closeMic = () => {
    clearInterval(ticker.current);
    stream.current?.getTracks().forEach(track => track.stop()); stream.current = null;
    void context.current?.close().catch(() => undefined); context.current = null;
    setLevel(0);
  };
  const stopSpeaking = () => { speakRun.current++; speaker.current?.stop(); speaker.current = null; sounding.current = false; };

  // One speaker per answer: sentences join its queue as they are written, and once the answer is over and all of it has
  // been said, Smara listens again (or shows the approval that is waiting).
  const voice = () => {
    if (speaker.current) return speaker.current;
    const run = ++speakRun.current;
    const own = createSpeaker(() => speakRun.current === run, () => undefined, on => {
      if (speakRun.current !== run) return;
      sounding.current = on;
      if (on && stageRef.current === "thinking") move("speaking");
      if (!on && stageRef.current === "speaking") move("thinking");
    });
    speaker.current = own;
    own.done.then(() => {
      if (speakRun.current !== run) return;
      speaker.current = null; sounding.current = false;
      if (approvalRef.current) move("approval"); else void listen();
    }, reason => {
      if (speakRun.current !== run) return;
      speaker.current = null; sounding.current = false;
      setError("Could not play the answer: " + String(reason)); move("error");
    });
    return own;
  };
  // The answer is over: say what is left, then listen. With nothing left to say, listen now.
  const endAnswer = () => { sent.current = ""; if (speaker.current) speaker.current.end(); else void listen(); };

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
      said.current = NOTHING_SAID; quiet.current = false;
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
    if (now === "speaking") {
      const working = Boolean(sent.current) && busyRef.current;
      stopSpeaking();
      if (approvalRef.current) move("approval");
      else if (working) { quiet.current = true; move("thinking"); }   // still working: quiet now, listen when it is done
      else void listen();
      return;
    }
    if (now === "paused" || now === "error") void listen();
  };
  const tapRef = useRef(tap); tapRef.current = tap;
  const approvalRef = useRef(approval); approvalRef.current = approval;
  itemsRef.current = items;
  const closeRef = useRef(onClose); closeRef.current = onClose;

  // Start, and everything off when the view closes. Asking for the voice status starts the voice helper now, so the first
  // clip does not wait for it.
  useEffect(() => {
    void voiceRequest("status").catch(() => undefined);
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

  // Follow the chat: the answer is said sentence by sentence while it is written; an approval is said and shown; once the
  // answer is over and said, Smara listens again.
  useEffect(() => {
    const now = stageRef.current;
    if (approval && (now === "listening" || now === "paused")) {     // a running job asks while nobody is speaking: stop listening and show it
      generation.current++; if (recorder.current?.state === "recording") recorder.current.stop(); closeMic(); move("thinking"); return;
    }
    if (now !== "thinking" && now !== "speaking" && now !== "approval") return;
    const mine = Boolean(sent.current);
    if (mine && !quiet.current) {
      const ready = nextSpeech(items, sent.current, before.current, said.current, !busy, spokenSummary, SPOKEN_LIMIT);
      if (ready.said.id !== said.current.id) setReply("");          // a newer reply: the caption follows it
      said.current = ready.said;
      if (ready.text) { setReply(previous => previous ? previous + " " + ready.text : ready.text); voice().add(ready.text); }
    }
    if (approval) {
      if (now !== "approval") move("approval");
      if (saidApproval.current !== approvalTitle) { saidApproval.current = approvalTitle; voice().add(spokenApproval(approvalTitle, agentName)); }
      return;
    }
    if (now === "approval") move(sounding.current ? "speaking" : "thinking");
    if (!mine) { if (!busy) endAnswer(); return; }                 // opened while another job ran: wait for it, then listen
    const progress = talkProgress(items, sent.current, busy, before.current);
    if (progress === "answered" || (progress === "seen" && !busy && quiet.current)) { endAnswer(); return; }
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
        <p className="talk-hint">{error || note || (stage === "speaking" && busy && sent.current ? "Tap to quiet it. Everything stays in the chat." : talkHint(stage))}</p>
        {(stage === "thinking" || stage === "transcribing" || stage === "speaking") && busy && <button type="button" className="talk-stop" onClick={onStop}>Stop</button>}
      </div>
      {approval && <div className="talk-approval">{approval}</div>}
      <div className="talk-captions" aria-live="polite">
        {heard && <p className="talk-you"><span>You</span>{heard}</p>}
        {reply && <p className="talk-smara"><span>{agentName}</span>{reply}</p>}
      </div>
    </>}
  </div>;
}
