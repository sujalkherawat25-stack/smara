import { useEffect, useRef, useState, type ReactNode } from "react";
import { createSpeaker, prepareSpeech, voiceRequest, type Speaker } from "./NativeVoice";
import { SPOKEN_LIMIT, spokenSummary } from "./voiceFlow";
import { NOTHING_SAID, TALK_ACKS, createEndpointer, knownIds, latestStep, loadTalkConsent, nextSpeech, progressLine, rmsLevel, saveTalkConsent, spokenApproval, stepKind, talkHint, talkLabel, talkProgress, workingSpeech, type Said, type TalkStage } from "./talkFlow";

type TalkItem = { id?: string; kind: string; text?: string; tool?: string; status?: string };

const MAX_CLIP = 2 * 1024 * 1024;

/**
 * Talk with Smara: a full-window, hands-free conversation in the open chat. Everything said and answered also stays in the
 * chat, so closing this view loses nothing.
 */
export default function NativeTalk({ agentName, voice: agentVoice = "ishita", items, busy, approval, approvalTitle, onSend, onStop, onClose }: {
  agentName: string;
  /** The agent's own voice: Smara a woman's, each employee theirs. */
  voice?: string;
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
  // Following a job: the owner's own message (sent holds its words), or one Smara started itself, like reading a teammate's
  // report (sent is empty). While it runs, a short "on it" and now and then a line on what it is doing.
  const following = useRef(false), acked = useRef(false), spokeAt = useRef(0), lastStep = useRef(""), seenAtListen = useRef<Set<string>>(new Set());
  // The mic run that is open now (0: closed), so a second one is never opened on top of it.
  const micOn = useRef(0);
  const [tick, setTick] = useState(0);
  const busyRef = useRef(busy); busyRef.current = busy;
  const move = (next: TalkStage) => { stageRef.current = next; setStage(next); };

  const closeMic = () => {
    clearInterval(ticker.current);
    stream.current?.getTracks().forEach(track => track.stop()); stream.current = null;
    void context.current?.close().catch(() => undefined); context.current = null;
    micOn.current = 0;
    setLevel(0);
  };
  /** Closes a mic that is only waiting for the owner to speak while Smara works; what it heard so far is dropped. */
  const quietMic = () => {
    if (!micOn.current || stageRef.current === "hearing") return;
    generation.current++;
    if (recorder.current?.state === "recording") recorder.current.stop();
    closeMic();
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
      if (on) spokeAt.current = Date.now();
      if (on && stageRef.current === "thinking") { quietMic(); move("speaking"); }   // its own voice must never be recorded
      if (!on && stageRef.current === "speaking") move("thinking");                // the mic opens again while it works
    }, agentVoice);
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
  const endAnswer = () => { sent.current = ""; following.current = false; setNote(""); if (speaker.current) speaker.current.end(); else void listen(); };
  /** Starts following a message: its replies are said as they are written. Empty words: a job Smara started itself. */
  const follow = (words: string, seen: Set<string>) => {
    sent.current = words; before.current = seen; sentAt.current = Date.now(); seenIdleSince.current = null; saidApproval.current = "";
    said.current = NOTHING_SAID; quiet.current = false; following.current = true; acked.current = !words; lastStep.current = "";
  };

  const transcribe = async (blob: Blob, run: number) => {
    move("transcribing");
    try {
      const bytes = new Uint8Array(await blob.arrayBuffer()); let binary = "";
      for (let offset = 0; offset < bytes.length; offset += 8192) binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
      const result = await voiceRequest<{ transcript: string }>("transcribe", { audio: btoa(binary), mime: blob.type.split(";")[0], language: "unknown" });
      if (generation.current !== run) return;
      const text = (result.transcript ?? "").trim();
      // Heard nothing in words. While Smara works that was only noise: keep waiting quietly, the job goes on.
      if (!text && busyRef.current) { move("thinking"); void listen(true); return; }
      if (!text) { setNote("I didn't catch that. Say it again?"); void listen(); return; }
      setHeard(text); setReply(""); setNote("");
      // Said while Smara works: it reaches the running job (as a typed message does) and its answer is said instead.
      if (speaker.current && busyRef.current) stopSpeaking();
      follow(text, knownIds(itemsRef.current));
      move("thinking");
      onSend(text);
    } catch (reason) {
      if (generation.current !== run) return;
      // While Smara works a failed clip must not end Talk: say so and keep listening, the job goes on.
      if (busyRef.current) { setNote("I couldn't hear that clearly. Say it again?"); move("thinking"); void listen(true); return; }
      setError(String(reason)); move("error");
    }
  };

  /** Opens the mic. `working`: Smara is busy, so the screen keeps saying it works, and the mic waits for the owner to speak. */
  const listen = async (working = false) => {
    const run = ++generation.current;
    closeMic(); setError("");
    micOn.current = run;
    if (!working) { move("listening"); seenAtListen.current = knownIds(itemsRef.current); }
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
        if (!send) {
          // Nobody spoke for a while. While Smara works, just keep waiting for the owner; otherwise the mic rests.
          if (working) { if (stageRef.current === "thinking" && !sounding.current) void listen(true); }
          else move("paused");
          return;
        }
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
        if (signal === "speaking" && (stageRef.current === "listening" || stageRef.current === "thinking")) move("hearing");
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
      const working = following.current && busyRef.current;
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
    if (stageRef.current !== "consent") prepareSpeech(TALK_ACKS, agentVoice);   // "on it" plays the moment it is needed
    if (stageRef.current === "listening") void listen();
    else if (stageRef.current === "thinking") follow("", knownIds(itemsRef.current));   // opened mid-job: say its answer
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
    if ((approval || busy) && (now === "listening" || now === "paused")) {
      // A job started while nobody was speaking (a teammate's report came back, or a running job asks): follow it, so its
      // answer or question is said.
      generation.current++; if (recorder.current?.state === "recording") recorder.current.stop(); closeMic();
      if (!following.current) follow("", seenAtListen.current);
      move("thinking"); return;
    }
    if (now !== "thinking" && now !== "speaking" && now !== "approval") return;
    const mine = Boolean(sent.current);
    if (following.current && !quiet.current) {
      const ready = nextSpeech(items, sent.current, before.current, said.current, !busy, spokenSummary, SPOKEN_LIMIT);
      if (ready.said.id !== said.current.id) setReply("");          // a newer reply: the caption follows it
      said.current = ready.said;
      if (ready.text) { setReply(previous => previous ? previous + " " + ready.text : ready.text); voice().add(ready.text); }
      else if (mine && busy && !approval) {
        // Nothing to say yet: "on it" once, then now and then what it is doing, never a stream of chatter.
        const step = stepKind(latestStep(items, before.current)), at = Date.now();
        const what = workingSpeech({ sinceSent: at - sentAt.current, sinceSpoke: at - Math.max(spokeAt.current, sentAt.current), acked: acked.current,
          saidAnything: said.current.chars > 0, step, lastStep: lastStep.current });
        if (what === "ack") { acked.current = true; lastStep.current = step; voice().add(TALK_ACKS[Math.floor(at / 1000) % TALK_ACKS.length]); }
        if (what === "progress") { lastStep.current = step; voice().add(progressLine(step)); }
      }
    }
    if (approval) {
      quietMic();
      if (now !== "approval") move("approval");
      if (saidApproval.current !== approvalTitle) { saidApproval.current = approvalTitle; voice().add(spokenApproval(approvalTitle, agentName)); }
      return;
    }
    if (now === "approval") move(sounding.current ? "speaking" : "thinking");
    // While it works and nothing is being said, the mic waits for the owner, who can add to the job or change it.
    if (stageRef.current === "thinking" && busy && !micOn.current && !sounding.current) void listen(true);
    if (!following.current) { if (!busy) endAnswer(); return; }
    if (!mine) {                                                   // a job Smara started itself: listen again once it is over and said
      if (!busy && talkProgress(items, "", busy, before.current) !== "pending") endAnswer();
      else if (!busy) { const wait = setTimeout(() => { if (stageRef.current === "thinking" && following.current) endAnswer(); }, 3000); return () => clearTimeout(wait); }
      return;
    }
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
  }, [items, busy, approval, approvalTitle, stage, tick]);

  // While a job runs, look again every second, so "on it" and progress lines come on time even when nothing changes.
  useEffect(() => {
    if (!busy || stage === "consent") return;
    const beat = setInterval(() => setTick(value => value + 1), 1000);
    return () => clearInterval(beat);
  }, [busy, stage]);

  const start = () => {
    saveTalkConsent(window.localStorage, true); prepareSpeech(TALK_ACKS, agentVoice);
    if (busy) { follow("", knownIds(itemsRef.current)); move("thinking"); } else void listen();
  };
  const scale = stage === "hearing" || stage === "listening" ? 1 + level * 0.35 : 1;

  return <div className="talk-view" role="dialog" aria-modal="true" aria-label={"Talk with " + agentName} data-stage={stage}>
    <div className="talk-top"><span className="talk-title">Talk with {agentName}</span><button type="button" className="talk-close" onClick={onClose}>End talk</button></div>
    {stage === "consent" ? <div className="talk-consent">
      <h2>Talk with {agentName}, hands-free</h2>
      <p>Speak normally, in Hindi, English or both. When you stop, {agentName} sends it, works on it, and answers out loud. While it works you can keep talking: what you say is added to the job. Now and then it tells you what it is doing.</p>
      <ul>
        <li>The microphone is on only while the screen says <b>Listening</b> or <b>you can talk</b>, never while {agentName} speaks.</li>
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
