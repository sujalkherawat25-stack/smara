import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";

const module = { exports: {} };
const code = ts.transpileModule(readFileSync(new URL("../src/talkFlow.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
vm.runInNewContext(code, { module, exports: module.exports, Set });
const { createEndpointer, createClip, downsample, encodeWav, isEcho, TALK_SPECULATE_MS, TALK_BARGE_IN_MS, CLIP_RATE, rmsLevel, talkLabel, talkHint, spokenApproval, talkProgress, knownIds, loadTalkConsent, saveTalkConsent, nextSpeech, NOTHING_SAID, TALK_TURN_LIMIT_MS, TALK_IDLE_MS, TALK_END_SILENCE_MS,
  latestStep, stepKind, progressLine, workingSpeech, TALK_ACK_AFTER_MS, TALK_PROGRESS_EVERY_MS, TALK_ACKS } = module.exports;
const voiceFlow = { exports: {} };
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../src/voiceFlow.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, { module: voiceFlow, exports: voiceFlow.exports });
const { spokenSummary, SPOKEN_LIMIT } = voiceFlow.exports;

/** Feeds loudness readings every 50 ms: [level, milliseconds] pairs. Returns the first signal that is not "waiting"/"speaking" and when. */
function run(endpoint, plan) {
  let now = 1000, seen = [];
  for (const [level, ms] of plan) {
    for (let elapsed = 0; elapsed < ms; elapsed += 50) {
      now += 50;
      const signal = endpoint.push(level, now);
      if (!seen.length || seen[seen.length - 1][0] !== signal) seen.push([signal, now - 1000]);
      if (signal === "end" || signal === "limit" || signal === "idle") return seen;
    }
  }
  return seen;
}

test("loudness is the root mean square of the samples, 0 for none", () => {
  assert.equal(rmsLevel([]), 0);
  assert.equal(rmsLevel([0, 0, 0]), 0);
  assert.ok(Math.abs(rmsLevel([0.5, -0.5, 0.5, -0.5]) - 0.5) < 1e-9);
});

test("a sentence followed by a pause ends the turn under a second after the speaker stops", () => {
  assert.equal(TALK_END_SILENCE_MS, 700);
  const seen = run(createEndpointer(), [[0.004, 400], [0.08, 2000], [0.003, 3000]]);
  // "pause": 300 ms into the quiet the words so far already go to speech-to-text, so they are ready when the turn ends.
  assert.deepEqual(seen.map(([signal]) => signal), ["waiting", "speaking", "pause", "speaking", "end"]);
  assert.ok(seen[2][1] >= 2400 + TALK_SPECULATE_MS && seen[2][1] <= 2400 + 450, `guessed at ${seen[2][1]}`);
  const ended = seen.at(-1)[1];
  assert.ok(ended >= 2400 + 700 && ended <= 2400 + 850, `ended at ${ended}`);
});

test("a short breath in the middle of a sentence does not cut the person off", () => {
  const seen = run(createEndpointer(), [[0.004, 400], [0.08, 1000], [0.003, 600], [0.08, 1000], [0.003, 3000]]);
  assert.equal(seen.filter(([signal]) => signal === "end").length, 1);
  assert.ok(seen.at(-1)[1] > 3000, "the turn ended only after the second half of the sentence");
  // the guess made in the breath is dropped when the person goes on
  assert.deepEqual(seen.map(([signal]) => signal), ["waiting", "speaking", "pause", "speaking", "resume", "speaking", "pause", "speaking", "end"]);
});

test("a click or a cough shorter than 180 ms is not speech, and nobody speaking ends as idle with nothing sent", () => {
  const seen = run(createEndpointer(), [[0.004, 400], [0.3, 100], [0.004, TALK_IDLE_MS]]);
  assert.deepEqual(seen.map(([signal]) => signal), ["waiting", "idle"]);
});

test("a steady fan or street noise raises the bar, so it is not taken for a voice", () => {
  const endpoint = createEndpointer();
  const seen = run(endpoint, [[0.02, 400], [0.022, 5000]]);
  assert.ok(endpoint.threshold > 0.05, `threshold ${endpoint.threshold}`);
  assert.ok(!seen.some(([signal]) => signal === "speaking"));
});

test("talking non-stop is cut 25 seconds after the person started and still sent", () => {
  const seen = run(createEndpointer(), [[0.004, 400], [0.1, 40000]]);
  assert.equal(seen.at(-1)[0], "limit");
  const began = seen.find(([signal]) => signal === "speaking")[1];
  assert.ok(seen.at(-1)[1] - began >= TALK_TURN_LIMIT_MS && seen.at(-1)[1] - began <= TALK_TURN_LIMIT_MS + 100);
});

test("someone who starts talking at once is still heard (the quiet end of the first moment sets the bar)", () => {
  const seen = run(createEndpointer(), [[0.002, 100], [0.09, 1500], [0.002, 2000]]);
  assert.deepEqual(seen.map(([signal]) => signal), ["waiting", "speaking", "pause", "speaking", "end"]);
});

test("speaking over Smara counts only after half a second, above what is left of its own voice", () => {
  // Smara's voice leaks into the microphone at 0.02 during the first moment: the bar is set over it (boost).
  const barge = () => createEndpointer({ minSpeechMs: TALK_BARGE_IN_MS, boost: 1.6, idleMs: Infinity });
  let seen = run(barge(), [[0.02, 400], [0.03, 3000]]);                            // its own voice, a little louder: not the owner
  assert.ok(!seen.some(([signal]) => signal === "speaking"));
  seen = run(barge(), [[0.02, 400], [0.2, 300], [0.02, 1000]]);                    // a cough
  assert.ok(!seen.some(([signal]) => signal === "speaking"));
  seen = run(barge(), [[0.02, 400], [0.2, 2000], [0.01, 2000]]);                   // the owner talks over it
  const spoke = seen.find(([signal]) => signal === "speaking")[1];
  assert.ok(spoke >= 400 + TALK_BARGE_IN_MS && spoke <= 400 + TALK_BARGE_IN_MS + 100, `spoke at ${spoke}`);
  assert.equal(seen.at(-1)[0], "end");
  assert.ok(!run(barge(), [[0.02, 400], [0.02, 60000]]).some(([signal]) => signal === "idle"));   // it never rests while Smara speaks
});

test("the head start can be turned off", () => {
  const seen = run(createEndpointer({ speculateMs: 0 }), [[0.004, 400], [0.08, 2000], [0.003, 3000]]);
  assert.deepEqual(seen.map(([signal]) => signal), ["waiting", "speaking", "end"]);
});

test("a clip keeps only a moment before the person starts, then all of their turn", () => {
  const clip = createClip(100, 1000);                                               // 100 samples kept before the start
  for (let index = 0; index < 50; index++) clip.push(new Float32Array(10).fill(index));     // 500 samples of silence or Smara
  assert.ok(clip.samples().length >= 100 && clip.samples().length <= 110, `kept ${clip.samples().length}`);
  assert.equal(clip.samples()[0], 40);                                              // only the newest stay
  clip.begin();
  for (let index = 0; index < 300; index++) clip.push(new Float32Array(10).fill(1));
  assert.ok(clip.samples().length >= 3100 && clip.samples().length <= 3110, `kept ${clip.samples().length}`);
  clip.reset();
  assert.equal(clip.samples().length, 0);
});

test("a clip goes out as a 16 kHz mono WAV", () => {
  const microphone = new Float32Array(48000).fill(0.5);                             // one second at 48 kHz
  const samples = downsample(microphone, 48000);
  assert.equal(samples.length, CLIP_RATE);
  assert.ok(Math.abs(samples[100] - 0.5) < 1e-6);
  const wav = encodeWav(samples);
  const text = (from, to) => String.fromCharCode(...wav.slice(from, to));
  assert.equal(text(0, 4), "RIFF"); assert.equal(text(8, 12), "WAVE"); assert.equal(text(36, 40), "data");
  const view = new DataView(wav.buffer);
  assert.equal(view.getUint32(24, true), 16000); assert.equal(view.getUint16(22, true), 1); assert.equal(view.getUint16(34, true), 16);
  assert.equal(wav.length, 44 + 2 * CLIP_RATE);
  assert.ok(Math.abs(view.getInt16(44 + 200, true) - 0.5 * 0x7fff) <= 1);
  assert.equal(encodeWav(new Float32Array([2, -2])).length, 48);                    // loud samples are clipped, not wrapped
  assert.equal(new DataView(encodeWav(new Float32Array([2, -2])).buffer).getInt16(44, true), 0x7fff);
});

test("Smara's own voice coming back is told from the owner's words", () => {
  const said = "Okay, on it. I found three invoices from Sharma Traders that are still unpaid.";
  assert.equal(isEcho("three invoices from Sharma traders", said), true);
  assert.equal(isEcho("", said), true);
  assert.equal(isEcho("stop, send it to Mehta instead", said), false);
  assert.equal(isEcho("नहीं, रुको", said), false);
  assert.equal(isEcho("no wait, only the unpaid ones from last month", said), false);
});

test("junk readings never break the endpointer", () => {
  const endpoint = createEndpointer();
  for (let index = 0; index < 20; index++) assert.ok(["waiting", "speaking"].includes(endpoint.push(Number.NaN, 1000 + index * 50)));
  assert.equal(endpoint.push(-5, 3000), "waiting");
});

test("every stage has a plain label, and approvals say they are never given by voice", () => {
  for (const stage of ["consent", "listening", "hearing", "transcribing", "thinking", "approval", "speaking", "paused", "error"]) assert.ok(talkLabel(stage, "Kiran").length > 3, stage);
  assert.equal(talkLabel("approval", "Kiran"), "Kiran needs your OK");
  assert.match(talkHint("approval"), /never given by voice/);
  assert.match(talkHint("speaking"), /interrupt/);
});

test("Smara says the card's own question out loud, and asks for a tap", () => {
  assert.equal(spokenApproval("Send this email to Sharma Traders?"), "I need your OK. Send this email to Sharma Traders? Please check the screen and tap.");
  assert.equal(spokenApproval("  ", "Kiran"), "Kiran needs your OK on the screen.");
  assert.ok(spokenApproval("x".repeat(500)).length < 260);
});

test("the answer counts only once the spoken message is in the chat and the reply has finished", () => {
  const items = [{ id: "u1", kind: "user", text: "Who owes me the most?" }];
  assert.equal(talkProgress([], "Who owes me the most?", true), "pending");
  assert.equal(talkProgress(items, "Who owes me the most?", true), "seen");
  const answered = [...items, { id: "a1", kind: "assistant", text: "Sharma Traders, ₹1,20,000." }];
  assert.equal(talkProgress(answered, "who owes me the MOST?", true), "seen");
  assert.equal(talkProgress(answered, "Who owes me the most?", false), "answered");
  assert.equal(talkProgress([...items, { id: "t1", kind: "command", text: "ls" }], "Who owes me the most?", false), "seen");
});

test("saying the same short thing twice waits for the new answer, not the old one", () => {
  const old = [{ id: "u1", kind: "user", text: "okay" }, { id: "a1", kind: "assistant", text: "First answer" }];
  const before = knownIds(old);
  assert.equal(talkProgress(old, "okay", false, before), "pending");
  const next = [...old, { id: "u2", kind: "user", text: "okay" }];
  assert.equal(talkProgress(next, "okay", true, before), "seen");
  assert.equal(talkProgress([...next, { id: "a2", kind: "assistant", text: "Second answer" }], "okay", false, before), "answered");
});

test("permission to talk is remembered on this PC only when given, and blocked storage means asking again", () => {
  const data = new Map(), store = { getItem: k => data.get(k) ?? null, setItem: (k, v) => data.set(k, v), removeItem: k => data.delete(k) };
  assert.equal(loadTalkConsent(store), false);
  saveTalkConsent(store, true); assert.equal(loadTalkConsent(store), true);
  saveTalkConsent(store, false); assert.equal(loadTalkConsent(store), false);
  assert.equal(loadTalkConsent({ getItem() { throw new Error("blocked"); } }), false);
});

/** Feeds a reply as it is written, piece by piece, and returns what Talk would say at each step. */
function stream(pieces, { final = true, before = new Set(), sent = "kitne bills baaki hain", id = "r1", extra = [] } = {}) {
  let said = NOTHING_SAID, text = "";
  const spoken = [];
  pieces.forEach((piece, index) => {
    text += piece;
    const last = final && index === pieces.length - 1;
    const items = [{ id: "u1", kind: "user", text: sent }, ...extra, { id, kind: "assistant", text }];
    const ready = nextSpeech(items, sent, before, said, last, spokenSummary, SPOKEN_LIMIT);
    said = ready.said;
    if (ready.text) spoken.push(ready.text);
  });
  return { spoken, said };
}

test("Talk starts saying the answer at its first finished sentence, while the rest is still being written", () => {
  const { spoken } = stream(["Your three bills ", "are ready. The big", "gest is from a made-up trader. T", "otal is ₹42,000"]);
  assert.deepEqual(spoken, ["Your three bills are ready.", "The biggest is from a made-up trader.", "Total is ₹42,000"]);
});

test("nothing unfinished is said before the answer is over", () => {
  const { spoken } = stream(["Your three bills ", "are ready"], { final: false });
  assert.deepEqual(spoken, []);
});

test("list numbers, 'Rs. 500' and 'e.g. this' are not taken for sentence ends", () => {
  assert.deepEqual(stream(["Here is the plan:\n1. Call", " the supplier\n2. Send", " the made-up quote"]).spoken,
    ["Here is the plan:", "Call the supplier", "Send the made-up quote"]);
  const midway = stream(["Pay Rs. 500 today, e.g. by UPI. Then"], { final: false }).spoken;
  assert.deepEqual(midway, ["Pay Rs. 500 today, e.g. by UPI."]);
});

test("an open code block or a table row is never cut in the middle", () => {
  assert.deepEqual(stream(["Run this:\n```\nprint(1). Then more. And"], { final: false }).spoken, ["Run this:"]);
  assert.deepEqual(stream(["| Name. A | Amount |"], { final: false }).spoken, []);
  assert.deepEqual(stream(["Totals below.\n| Name | Amount |\n", "|---|---|\n| A. B | 10 |\n", "That is all."]).spoken, ["Totals below.", "That is all."]);
});

test("Hindi sentences end at the danda", () => {
  assert.deepEqual(stream(["आपके तीन बिल तैयार हैं। सबसे बड़ा"], { final: false }).spoken, ["आपके तीन बिल तैयार हैं।"]);
});

test("a newer reply takes over: the older one's unfinished words are not said", () => {
  const sent = "check my files";
  let said = NOTHING_SAID;
  const first = [{ id: "u1", kind: "user", text: sent }, { id: "a1", kind: "assistant", text: "Checking your files now. One moment" }];
  let ready = nextSpeech(first, sent, new Set(), said, false, spokenSummary);
  assert.equal(ready.text, "Checking your files now."); said = ready.said;
  const later = [...first, { id: "t1", kind: "tool", text: "read 3 files" }, { id: "a2", kind: "assistant", text: "Found 3 made-up files. All good." }];
  ready = nextSpeech(later, sent, new Set(), said, true, spokenSummary);
  assert.equal(ready.text, "Found 3 made-up files. All good."); assert.equal(ready.said.id, "a2");
});

test("a long answer is said only up to the spoken limit; the rest stays on screen", () => {
  const sentence = "This made-up line keeps the owner informed about the order. ";
  const { spoken, said } = stream(Array.from({ length: 12 }, () => sentence));
  const total = spoken.join(" ").length;
  assert.ok(total <= SPOKEN_LIMIT + 2 && total > SPOKEN_LIMIT / 2, `said ${total} characters`);
  assert.equal(said.chars, SPOKEN_LIMIT);
});

test("an answer from before the spoken message is never said again", () => {
  const items = [{ id: "u0", kind: "user", text: "okay" }, { id: "a0", kind: "assistant", text: "Old answer." }, { id: "u1", kind: "user", text: "okay" }];
  const ready = nextSpeech(items, "okay", new Set(["u0", "a0"]), NOTHING_SAID, true, spokenSummary);
  assert.equal(ready.text, "");
});

test("a job Smara started itself (a teammate's report) has its answer said: every reply after what was on screen", () => {
  const before = new Set(["u1", "a1"]);
  const items = [{ id: "u1", kind: "user", text: "Ask Dev for the quote" }, { id: "a1", kind: "assistant", text: "Dev is on it." },
    { id: "r1", kind: "separator", text: "Dev finished the job" }, { id: "a2", kind: "assistant", text: "Dev made the quote. It is Rs 70,800. Shall I send it?" }];
  const clean = text => text;
  const spoken = nextSpeech(items, "", before, NOTHING_SAID, true, clean);
  assert.equal(spoken.text, "Dev made the quote. It is Rs 70,800. Shall I send it?");
  assert.equal(talkProgress(items, "", false, before), "answered");
  assert.equal(talkProgress(items.slice(0, 3), "", true, before), "seen");
  assert.equal(talkProgress(items.slice(0, 2), "", false, before), "pending");      // nothing new yet
  assert.equal(nextSpeech(items.slice(0, 2), "", before, NOTHING_SAID, true, clean).text, "");   // the old reply is never said again
});

test("what Smara is doing is said in a person's words, one kind of step at a time", () => {
  const before = new Set(["u1"]);
  const items = [{ id: "u1", kind: "user", text: "make the gst summary" }, { id: "t1", kind: "mcpToolCall", tool: "table_calc", text: "Table · calc" },
    { id: "a1", kind: "assistant", text: "Working on it" }];
  assert.equal(latestStep(items, before).id, "t1");
  assert.equal(latestStep(items.slice(0, 1), before), null);                       // no step since the message
  assert.equal(stepKind(latestStep(items, before)), "working out the figures");
  assert.equal(stepKind({ kind: "mcpToolCall", tool: "team_delegate" }), "handing the job over");
  assert.equal(stepKind({ kind: "mcpToolCall", tool: "browser_click" }), "working in the browser");
  assert.equal(stepKind({ kind: "commandExecution" }), "running a step on your PC");
  assert.equal(stepKind({ kind: "mcpToolCall", tool: "something_new" }), "working through the steps");
  assert.equal(stepKind(null), "");
  assert.equal(progressLine("working out the figures"), "Still on it. I'm working out the figures.");
});

test("while it works: 'on it' once and soon, then a progress line only now and then and only for a new kind of step", () => {
  const base = { sinceSent: 0, sinceSpoke: 0, acked: false, saidAnything: false, step: "", lastStep: "" };
  assert.equal(workingSpeech(base), "");                                            // a quick answer may still come
  assert.equal(workingSpeech({ ...base, step: "going through the files" }), "ack");  // it went straight to work
  assert.equal(workingSpeech({ ...base, sinceSent: TALK_ACK_AFTER_MS }), "ack");
  assert.equal(workingSpeech({ ...base, sinceSent: 9000, saidAnything: true }), "");   // it already started answering
  const acked = { ...base, acked: true, step: "going through the files", lastStep: "going through the files" };
  assert.equal(workingSpeech({ ...acked, sinceSpoke: 60_000 }), "");                // the same kind of step: nothing new to say
  assert.equal(workingSpeech({ ...acked, step: "working out the figures", sinceSpoke: TALK_PROGRESS_EVERY_MS - 1 }), "");
  assert.equal(workingSpeech({ ...acked, step: "working out the figures", sinceSpoke: TALK_PROGRESS_EVERY_MS }), "progress");
  assert.ok(TALK_ACKS.length >= 1 && TALK_ACKS.every(line => line.length < 30));
  assert.equal(talkLabel("thinking", "Smara"), "Smara is working on it… you can talk");
  assert.match(talkHint("thinking"), /added to the job/);
});
