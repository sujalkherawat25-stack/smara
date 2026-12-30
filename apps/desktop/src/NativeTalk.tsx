import { useEffect, useRef, useState, type ReactNode } from "react";
import { createSpeaker, prepareSpeech, voiceRequest, type Speaker } from "./NativeVoice";
import { SPOKEN_LIMIT, spokenSummary } from "./voiceFlow";
import { NOTHING_SAID, TALK_ACKS, TALK_BARGE_IN_MS, createClip, createEndpointer, downsample, encodeWav, isEcho, knownIds, latestStep, loadTalkConsent, nextSpeech, progressLine, rmsLevel, saveTalkConsent, spokenApproval, stepKind, talkHint, talkLabel, talkProgress, workingSpeech, type Said, type TalkStage } from "./talkFlow";

type TalkItem = { id?: string; kind: string; text?: string; tool?: string; status?: string };

const MAX_CLIP = 2 * 1024 * 1024;

/** What the microphone listens for in one turn: the owner's own turn ("listen"), the owner adding to a running job ("work"),
 *  or the owner speaking over Smara ("barge"). `guess` holds the words being read during a pause. */
type Ear = { run: number; mode: "listen" | "work" | "barge"; endpoint: ReturnType<typeof createEndpointer>; clip: ReturnType<typeof createClip>; guess: Promise<string> | null; guessed: boolean };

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
  const finishRef = useRef<(send: boolean) => void>(() => undefined);
  const speakRun = useRef(0), speaker = useRef<Speaker | null>(null), sounding = useRef(false);
  const sent = useRef(""), before = useRef<Set<string>>(new Set()), itemsRef = useRef(items), seenIdleSince = useRef<number | null>(null), sentAt = useRef(0), saidApproval = useRef("");
  // How much of this answer has been said, and whether a tap quieted the rest of it.
  const said = useRef<Said>(NOTHING_SAID), quiet = useRef(false);
  // Following a job: the owner's own message (sent holds its words), or one Smara started itself, like reading a teammate's
  // report (sent is empty). While it runs, a short "on it" and now and then a line on what it is doing.
  const following = useRef(false), acked = useRef(false), spokeAt = useRef(0), lastStep = useRef(""), seenAtListen = useRef<Set<string>>(new Set());
  // The microphone, open for the whole conversation until it rests, and what it listens for now (the turn, by `run`).
  const mic = useRef<{ stream: MediaStream; context: AudioContext; node: ScriptProcessorNode } | null>(null), opening = useRef<Promise<void> | null>(null);
  const ear = useRef<Ear | null>(null), micEpoch = useRef(0);
  // The ear's run while one is armed (0: nothing is listened for), so a second one is never armed on top of it.
  const micOn = useRef(0);
  // What Smara has said in this answer (to tell its own voice from the owner's), whether the owner is speaking over it, and how
  // often that turned out to be only noise or its own voice (after two, it stops listening while it speaks, for this answer).
  const spoken = useRef(""), barged = useRef(false), falseBarges = useRef(0), smooth = useRef(0);
  const [tick, setTick] = useState(0);
  const busyRef = useRef(busy); busyRef.current = busy;
  const move = (next: TalkStage) => { stageRef.current = next; setStage(next); };

  const closeMic = () => {
    micEpoch.current++; opening.current = null; ear.current = null; micOn.current = 0;
    const open = mic.current; mic.current = null;
    if (open) { open.node.onaudioprocess = null; open.stream.getTracks().forEach(track => track.stop()); void open.context.close().catch(() => undefined); }
    setLevel(0);
  };
  /** Stops listening while the owner is not in the middle of saying something; what was heard so far is dropped. */
  const quietMic = () => {
    if (stageRef.current === "hearing") return;
    generation.current++; ear.current = null; micOn.current = 0;
  };
  const stopSpeaking = () => { speakRun.current++; speaker.current?.stop(); speaker.current = null; sounding.current = false; barged.current = false; };
  const say = (text: string) => { spoken.current = (spoken.current + " " + text).slice(-2000); voice().add(text); };

  // One speaker per answer: sentences join its queue as they are written, and once the answer is over and all of it has
  // been said, Smara listens again (or shows the approval that is waiting).
  const voice = () => {
    if (speaker.current) return speaker.current;
    const run = ++speakRun.current;
    const own = createSpeaker(() => speakRun.current === run, () => undefined, on => {
      if (speakRun.current !== run) return;
      const was = sounding.current;
      sounding.current = on;
      if (on) spokeAt.current = Date.now();
      // The answer begins while the owner is in the middle of saying something: it waits, as when they speak over it.
      if (on && stageRef.current === "hearing" && ear.current) { ear.current.mode = "barge"; barged.current = true; own.pause(); return; }
      if (on && stageRef.current === "thinking") move("speaking");
      if (!on && stageRef.current === "speaking") move("thinking");
      if (was !== on) relisten();                       // while it speaks the mic waits only for the owner to speak over it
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
    spoken.current = ""; falseBarges.current = 0;
  };

  /** The words in a clip. The clip is a WAV of only the owner's turn (see createClip). */
  const hear = (samples: Float32Array): Promise<string> => {
    const bytes = encodeWav(samples);
    if (bytes.length > MAX_CLIP) return Promise.reject(new Error("That was too long to send in one go."));
    let binary = "";
    for (let offset = 0; offset < bytes.length; offset += 8192) binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
    const words = voiceRequest<{ transcript: string }>("transcribe", { audio: btoa(binary), mime: "audio/wav", language: "unknown" }).then(result => (result.transcript ?? "").trim());
    words.catch(() => undefined);                         // a guess dropped because the owner went on is not an error
    return words;
  };

  const transcribe = async (words: Promise<string>, run: number, overSmara: boolean) => {
    move("transcribing");
    try {
      const text = await words;
      if (generation.current !== run) return;
      if (overSmara) {
        barged.current = false;
        // Only noise, or Smara's own voice through the speakers: it carries on where it stopped.
        if ((!text || isEcho(text, spoken.current)) && speaker.current) {
          falseBarges.current++; move("speaking"); speaker.current.resume(); relisten(); return;
        }
      }
      // Heard nothing in words. While Smara works that was only noise: keep waiting quietly, the job goes on.
      if (!text && busyRef.current) { move("thinking"); void listen(true); return; }
      if (!text) { setNote("I didn't catch that. Say it again?"); void listen(); return; }
      setHeard(text); setReply(""); setNote("");
      // The owner spoke: Smara stops talking. While it works the words reach the running job (as a typed message does).
      if (speaker.current) stopSpeaking();
      follow(text, knownIds(itemsRef.current));
      move("thinking");
      onSend(text);
    } catch (reason) {
      if (generation.current !== run) return;
      if (overSmara && speaker.current) { move("speaking"); speaker.current.resume(); relisten(); return; }
      // While Smara works a failed clip must not end Talk: say so and keep listening, the job goes on.
      if (busyRef.current) { setNote("I couldn't hear that clearly. Say it again?"); move("thinking"); void listen(true); return; }
      setError(String(reason)); move("error");
    }
  };

  /** One turn is over: send it (with the words already being read, if nothing was said after the guess began), or rest. */
  const finish = (current: Ear, send: boolean) => {
    if (ear.current !== current) return;
    ear.current = null; micOn.current = 0;
    if (!send) { closeMic(); move("paused"); return; }
    const samples = current.clip.samples();
    // The words already being read, if nothing was said after; if that early try failed, the whole turn is sent again.
    void transcribe(current.guess ? current.guess.catch(() => hear(samples)) : hear(samples), current.run, current.mode === "barge");
  };

  /** Every few milliseconds of sound from the microphone. */
  const onSound = (raw: Float32Array, rate: number) => {
    const current = ear.current, now = stageRef.current;
    if (!current || current.run !== generation.current || !["listening", "hearing", "thinking", "speaking"].includes(now)) return;
    const loud = rmsLevel(raw);
    smooth.current = smooth.current * 0.6 + loud * 0.4;
    if (now === "listening" || now === "hearing") setLevel(Math.min(1, smooth.current * 8));
    current.clip.push(downsample(raw, rate));
    switch (current.endpoint.push(loud, performance.now())) {
      case "speaking":
        current.clip.begin();
        if (current.mode === "barge") { barged.current = true; speaker.current?.pause(); }
        move("hearing"); break;
      // Start on the words so far; once per turn at most, so a turn costs the speech service two clips at the very most.
      case "pause": if (!current.guessed) { current.guessed = true; current.guess = hear(current.clip.samples()); } break;
      case "resume": current.guess = null; break;                                               // they went on: that guess is dropped
      case "end": case "limit": finish(current, true); break;
      case "idle": finish(current, false); break;
    }
  };

  const openMic = () => {
    if (mic.current) return Promise.resolve();
    if (opening.current) return opening.current;
    const epoch = micEpoch.current;
    const attempt = (async () => {
      if (!navigator.mediaDevices?.getUserMedia) throw new Error("This window cannot use the microphone.");
      // Echo cancellation keeps Smara's own voice out of what the microphone hears while it speaks.
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      // Closed while the window was still asking for the microphone (Talk ended): it is not left on. A Talk opened again
      // meanwhile made its own request.
      if (micEpoch.current !== epoch) { stream.getTracks().forEach(track => track.stop()); return; }
      const context = new AudioContext();
      void context.resume().catch(() => undefined);
      const node = context.createScriptProcessor(2048, 1, 1), mute = context.createGain(); mute.gain.value = 0;
      context.createMediaStreamSource(stream).connect(node); node.connect(mute); mute.connect(context.destination);
      node.onaudioprocess = event => onSoundRef.current(event.inputBuffer.getChannelData(0), context.sampleRate);
      mic.current = { stream, context, node };
    })();
    opening.current = attempt;
    attempt.then(() => undefined, () => undefined).finally(() => { if (opening.current === attempt) opening.current = null; });
    return attempt;
  };

  /** Listens for the owner. `working`: Smara is busy, so the screen keeps saying it works and the mic waits for the owner to
   *  speak. While Smara speaks, it waits for the owner to speak over it (a longer stretch of speech, above what is left of
   *  Smara's own voice); after two false alarms in one answer it does not listen while Smara speaks. */
  const listen = async (working = false) => {
    setError("");
    if (!working) { move("listening"); seenAtListen.current = knownIds(itemsRef.current); }
    const mode: Ear["mode"] = sounding.current ? "barge" : working ? "work" : "listen";
    if (mode === "barge" && falseBarges.current >= 2) { quietMic(); return; }
    const run = ++generation.current;
    ear.current = { run, mode, guess: null, guessed: false, clip: createClip(800),
      endpoint: createEndpointer(mode === "barge" ? { minSpeechMs: TALK_BARGE_IN_MS, boost: 1.6, idleMs: Infinity } : mode === "work" ? { idleMs: Infinity } : {}) };
    micOn.current = run;
    finishRef.current = (yes: boolean) => { const current = ear.current; if (current?.run === run) finish(current, yes); };
    try { await openMic(); }
    catch (reason) { if (generation.current === run) { closeMic(); setError(String(reason)); move("error"); } }
  };
  /** Smara started or stopped speaking: listen the right way for it, unless the owner is in the middle of a turn. */
  const relisten = () => {
    const now = stageRef.current;
    if (now !== "thinking" && now !== "speaking") return;
    if (ear.current?.clip.open) return;
    void listen(true);
  };
  const onSoundRef = useRef(onSound); onSoundRef.current = onSound;

  // The circle: one tap does the obvious thing for what is happening now.
  const tap = () => {
    const now = stageRef.current;
    if (now === "listening") { finishRef.current(false); return; }
    if (now === "hearing") { finishRef.current(true); return; }
    if (now === "speaking") {
      const working = following.current && busyRef.current;
      stopSpeaking();
      if (approvalRef.current) move("approval");
      else if (working) { quiet.current = true; move("thinking"); void listen(true); }   // still working: quiet now, the owner can add to it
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
    return () => { generation.current++; closeMic(); stopSpeaking(); };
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
      quietMic();
      if (!following.current) follow("", seenAtListen.current);
      move("thinking"); return;
    }
    if (now !== "thinking" && now !== "speaking" && now !== "approval") return;
    const mine = Boolean(sent.current);
    if (following.current && !quiet.current) {
      const ready = nextSpeech(items, sent.current, before.current, said.current, !busy, spokenSummary, SPOKEN_LIMIT);
      if (ready.said.id !== said.current.id) setReply("");          // a newer reply: the caption follows it
      said.current = ready.said;
      if (ready.text) { setReply(previous => previous ? previous + " " + ready.text : ready.text); say(ready.text); }
      else if (mine && busy && !approval) {
        // Nothing to say yet: "on it" once, then now and then what it is doing, never a stream of chatter.
        const step = stepKind(latestStep(items, before.current)), at = Date.now();
        const what = workingSpeech({ sinceSent: at - sentAt.current, sinceSpoke: at - Math.max(spokeAt.current, sentAt.current), acked: acked.current,
          saidAnything: said.current.chars > 0, step, lastStep: lastStep.current });
        if (what === "ack") { acked.current = true; lastStep.current = step; say(TALK_ACKS[Math.floor(at / 1000) % TALK_ACKS.length]); }
        if (what === "progress") { lastStep.current = step; say(progressLine(step)); }
      }
    }
    if (approval) {
      quietMic();
      if (now !== "approval") move("approval");
      if (saidApproval.current !== approvalTitle) { saidApproval.current = approvalTitle; say(spokenApproval(approvalTitle, agentName)); }
      return;
    }
    if (now === "approval") { move(sounding.current ? "speaking" : "thinking"); relisten(); }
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
        <li>The microphone is on while you talk with {agentName}. While {agentName} speaks you can talk over it: it stops and listens. If it only heard itself or a noise, it carries on.</li>
        <li>Only your own turn goes out, from a moment before you start speaking until you stop. Silence and {agentName}'s voice before it are not sent.</li>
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
