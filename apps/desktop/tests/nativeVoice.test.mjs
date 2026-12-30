import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("../src/NativeVoice.tsx", import.meta.url), "utf8");
const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText;
const flowCode = ts.transpileModule(readFileSync(new URL("../src/voiceFlow.ts", import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
const flowModule = { exports: {} }; vm.runInNewContext(flowCode, { module: flowModule, exports: flowModule.exports });
function fixture({ readAloud = false, failRecorder = false, playbackError = false, auto = false, instant = false } = {}) {
  const saved = new Map(auto ? [["smara.voiceAutoTranscribe", "1"]] : []);
  const storage = { getItem: key => saved.get(key) ?? null, setItem: (key, value) => saved.set(key, value), removeItem: key => saved.delete(key) };
  const slots = [], effects = [], calls = []; let cursor = 0, dirty = true, tree, cleanup;
  let stoppedTracks = 0;
  const hooks = {
    useState(initial) { const index = cursor++; if (!(index in slots)) slots[index] = initial; return [slots[index], value => { slots[index] = value; dirty = true; }]; },
    useRef(initial) { const index = cursor++; return slots[index] ??= { current: initial }; },
    useEffect(effect) { const index = cursor++; if (!slots[index]) { slots[index] = true; effects.push(effect); } },
  };
  const jsx = (type, props) => ({ type, props: props || {} });
  const module = { exports: {} }; let instance;
  class Recorder {
    static isTypeSupported() { return true; }
    state = "inactive";
    constructor() { if (failRecorder) throw new Error("Synthetic recorder failure"); instance = this; }
    start() { this.state = "recording"; }
    stop() { this.state = "inactive"; this.ondataavailable({ data: new Blob(["synthetic audio"]) }); this.onstop(); }
  }
  class Audio {
    play() { return playbackError ? Promise.reject(new Error("Synthetic playback failure")) : Promise.resolve(); }
    pause() {}
  }
  const require = name => name === "react" ? hooks : name === "react/jsx-runtime" ? { jsx, jsxs: jsx } : name === "./voiceFlow" ? flowModule.exports : { invoke: async (_name, { request }) => { calls.push(request); return { transcript: "Synthetic voice transcript", audio: btoa("synthetic audio") }; } };
  vm.runInNewContext(code, { module, exports: module.exports, require, setInterval: () => 0, clearInterval() {}, navigator: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [{ stop() { stoppedTracks++; } }] }) } }, MediaRecorder: Recorder, Audio, URL: { createObjectURL: () => "blob:synthetic", revokeObjectURL() {} }, Blob, Uint8Array, btoa, atob, window: { confirm: () => readAloud, localStorage: storage }, setTimeout: () => 1, clearTimeout() {} });
  let transcript = "";
  const flush = async () => { for (let i = 0; i < 25; i++) { if (dirty) { dirty = false; cursor = 0; tree = readAloud ? module.exports.ReadAloud({ text: "Synthetic sentence. ".repeat(200) }) : module.exports.default({ disabled: false, instant, onTranscript: text => { transcript = text; } }); while (effects.length) cleanup = effects.shift()(); } await Promise.resolve(); } };
  const nodes = () => { const result = []; function walk(n) { if (Array.isArray(n)) n.forEach(walk); else if (n && typeof n === "object") { result.push(n); walk(n.props.children); } } walk(tree); return result; };
  const button = label => nodes().find(n => n.type === "button" && (n.props.children === label || n.props["aria-label"] === label));
  return { saved, module, calls, flush, button, nodes, close: () => cleanup(), transcript: () => transcript, stop: () => instance.stop(), stoppedTracks: () => stoppedTracks };
}

test("long read-aloud text is chunked without splitting surrogate pairs", () => {
  const f = fixture(); const text = "😀".repeat(4000);
  const chunks = f.module.exports.speechChunks(text);
  assert.equal(chunks.join(""), text); assert(chunks.every(c => c.length <= 500));
});
test("a long answer starts with its first sentence alone, so the voice starts sooner; short ones stay whole", () => {
  const { firstPiece } = fixture().module.exports;
  assert.deepEqual([...firstPiece("  Okay, on it.  ")], ["Okay, on it.", ""]);
  const answer = "I found three unpaid invoices from Sharma Traders. " + "The oldest is from October and the total is 48,500 rupees, which is more than last month. ".repeat(3);
  const [first, rest] = firstPiece(answer);
  assert.equal(first, "I found three unpaid invoices from Sharma Traders.");
  assert.equal(first + " " + rest, answer.trim());
  const hindi = "तीन बिल बाकी हैं। " + "सबसे पुराना अक्टूबर का है और कुल रकम अड़तालीस हज़ार पाँच सौ रुपये है। ".repeat(4);
  assert.equal(firstPiece(hindi)[0], "तीन बिल बाकी हैं।");
  const run = "word ".repeat(100), [head, tail] = firstPiece(run);           // no sentence end: cut at a space, nothing lost
  assert.ok(head.length <= 140 && head.length >= 40); assert.equal((head + " " + tail).replace(/\s+/g, " "), run.trim());
  const emoji = "😀".repeat(200), [a, b] = firstPiece(emoji);
  assert.equal(a + b, emoji);
});
test("packaged CSP permits local speech blobs but not remote media", () => {
  const config = JSON.parse(readFileSync(new URL("../src-tauri/tauri.conf.json", import.meta.url), "utf8"));
  const directive = config.app.security.csp.split(";").map(v => v.trim()).find(v => v.startsWith("media-src "));
  assert.equal(directive, "media-src 'self' blob:");
});
test("recording does not upload until explicit transcription and returns a draft only", async () => {
  const f = fixture(); await f.flush(); await f.button("Record voice").props.onClick(); await f.flush(); f.stop(); await f.flush();
  assert.equal(f.calls.length, 0); assert.equal(f.transcript(), "");
  await f.button("Turn into text").props.onClick(); await f.flush();
  assert.equal(f.calls.length, 1); assert.equal(f.calls[0].operation, "voice"); assert.equal(f.transcript(), "Synthetic voice transcript");
});
test("discarding a local recording uploads nothing", async () => {
  const f = fixture(); await f.flush(); await f.button("Record voice").props.onClick(); await f.flush(); f.stop(); await f.flush();
  f.button("Discard").props.onClick(); await f.flush(); assert.equal(f.calls.length, 0);
  assert.equal(f.button("Turn into text"), undefined);
});
test("unmount stops recording without publishing a clip or making a request", async () => {
  const f = fixture(); await f.flush(); await f.button("Record voice").props.onClick(); await f.flush(); f.close(); await f.flush();
  assert.equal(f.calls.length, 0); assert.equal(f.transcript(), "");
});
test("recording setup failures release the microphone without uploading", async () => {
  const f = fixture({ failRecorder: true }); await f.flush(); f.button("Record voice").props.onClick(); await f.flush();
  assert.equal(f.stoppedTracks(), 1); assert.equal(f.calls.length, 0);
  assert(f.nodes().some(n => n.props.role === "alert" && JSON.stringify(n.props.children).includes("Synthetic recorder failure")));
});
test("playback failures remain visible and stop further speech requests", async () => {
  const f = fixture({ readAloud: true, playbackError: true }); await f.flush(); f.button("Read aloud").props.onClick(); await f.flush();
  assert.equal(f.calls.length, 1); assert(f.button("Read aloud"));
  assert(f.nodes().some(n => n.props.role === "alert" && String(n.props.children).includes("Synthetic playback failure")));
});

test("one tap starts listening and shows a clock, a cancel and a stop; cancelling uploads nothing", async () => {
  const f = fixture(); await f.flush();
  assert.equal(f.nodes().some(n => n.props.className === "voice-bar"), false, "no extra panel before talking");
  await f.button("Record voice").props.onClick(); await f.flush();
  assert.ok(f.nodes().some(n => n.props.className === "voice-bar"), "the small recording bar shows");
  assert.ok(f.button("Stop and use this recording"), "the same big button now stops");
  f.button("Cancel recording").props.onClick(); await f.flush();
  assert.equal(f.calls.length, 0); assert.equal(f.nodes().some(n => n.props.className === "voice-bar"), false);
  assert.equal(f.stoppedTracks(), 1, "the microphone is released");
});
test("the first time Smara asks once; \"don't ask again\" is remembered and the next stop sends at once", async () => {
  const f = fixture(); await f.flush(); await f.button("Record voice").props.onClick(); await f.flush(); f.stop(); await f.flush();
  assert.equal(f.calls.length, 0, "nothing is sent before the owner agrees");
  await f.button("Turn into text, and don't ask again").props.onClick(); await f.flush();
  assert.equal(f.calls.length, 1); assert.equal(f.saved.get("smara.voiceAutoTranscribe"), "1");
  await f.button("Record voice").props.onClick(); await f.flush(); f.stop(); await f.flush();
  assert.equal(f.calls.length, 2, "tap to stop now sends it"); assert.equal(f.transcript(), "Synthetic voice transcript");
});
test("with the saved choice, stopping sends the clip without a review card", async () => {
  const f = fixture({ auto: true }); await f.flush(); await f.button("Record voice").props.onClick(); await f.flush(); f.stop(); await f.flush();
  assert.equal(f.calls.length, 1); assert.equal(f.calls[0].voice.language, "unknown", "language is detected, never a setting in the default flow");
  assert.equal(f.button("Turn into text"), undefined);
});

test("voice mode: stopping the recording turns it into text at once, with no extra question", async () => {
  const f = fixture({ instant: true }); await f.flush(); await f.button("Record voice").props.onClick(); await f.flush(); f.stop(); await f.flush();
  assert.equal(f.button("Turn into text"), undefined);
  assert.equal(f.calls.length, 1); assert.equal(f.transcript(), "Synthetic voice transcript");
});
test("read aloud picks the Hindi voice for Devanagari and the Indian English voice otherwise", async () => {
  const play = async (text) => { const f = fixture({ readAloud: true }); await f.module.exports.playSpeech(text, () => true, release => release?.()).catch(() => undefined); return f.calls.map(c => c.voice.language); };
  assert.deepEqual(await play("नमस्ते, आपका काम हो गया।"), ["hi-IN"]);
  assert.deepEqual(await play("Done, bhej diya. Kuch aur?"), ["en-IN"]);
});

const tick = async () => { for (let i = 0; i < 30; i++) await Promise.resolve(); };

test("Talk's speaker takes more words while it speaks and fetches the next clip before this one ends", async () => {
  const f = fixture({ readAloud: true });
  let release = null; const states = [];
  const speaker = f.module.exports.createSpeaker(() => true, done => { release = done; }, on => states.push(on));
  let settled = false; speaker.done.then(() => { settled = true; });
  speaker.add("First made-up sentence."); await tick();
  assert.equal(f.calls.length, 1); assert.equal(states.at(-1), true);
  speaker.add("Second made-up sentence."); await tick();
  assert.equal(f.calls.length, 2, "the next clip is fetched while the first plays");
  release(); await tick();
  assert.equal(f.calls.length, 2); assert.equal(typeof release, "function", "the second clip plays at once");
  release(); await tick();
  assert.equal(settled, false, "it waits for more words until told the answer is over");
  assert.equal(states.at(-1), false);
  speaker.end(); await tick();
  assert.equal(settled, true);
  assert.deepEqual(f.calls.map(c => c.voice.text), ["First made-up sentence.", "Second made-up sentence."]);
  assert.deepEqual(f.calls.map(c => c.voice.language), ["en-IN", "en-IN"]);
});

test("stopping the speaker silences it, drops what is queued and takes no more words", async () => {
  const f = fixture({ readAloud: true });
  const speaker = f.module.exports.createSpeaker(() => true, () => undefined);
  speaker.add("One made-up line."); speaker.add("Two made-up line."); speaker.add("Three made-up line."); await tick();
  assert.equal(f.calls.length, 2);
  speaker.stop(); await speaker.done;
  speaker.add("Four made-up line."); await tick();
  assert.equal(f.calls.length, 2);
});
