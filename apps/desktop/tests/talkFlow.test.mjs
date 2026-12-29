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
const { createEndpointer, rmsLevel, talkLabel, talkHint, spokenApproval, talkProgress, knownIds, loadTalkConsent, saveTalkConsent, nextSpeech, NOTHING_SAID, TALK_TURN_LIMIT_MS, TALK_IDLE_MS, TALK_END_SILENCE_MS } = module.exports;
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
  assert.equal(TALK_END_SILENCE_MS, 800);
  const seen = run(createEndpointer(), [[0.004, 400], [0.08, 2000], [0.003, 3000]]);
  assert.deepEqual(seen.map(([signal]) => signal), ["waiting", "speaking", "end"]);
  const ended = seen.at(-1)[1];
  assert.ok(ended >= 2400 + 800 && ended <= 2400 + 950, `ended at ${ended}`);
});

test("a short breath in the middle of a sentence does not cut the person off", () => {
  const seen = run(createEndpointer(), [[0.004, 400], [0.08, 1000], [0.003, 600], [0.08, 1000], [0.003, 3000]]);
  assert.equal(seen.filter(([signal]) => signal === "end").length, 1);
  assert.ok(seen.at(-1)[1] > 3000, "the turn ended only after the second half of the sentence");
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

test("talking non-stop is cut at the 25 second limit and still sent", () => {
  const seen = run(createEndpointer(), [[0.004, 400], [0.1, 40000]]);
  assert.equal(seen.at(-1)[0], "limit");
  assert.ok(seen.at(-1)[1] >= TALK_TURN_LIMIT_MS && seen.at(-1)[1] <= TALK_TURN_LIMIT_MS + 100);
});

test("someone who starts talking at once is still heard (the quiet end of the first moment sets the bar)", () => {
  const seen = run(createEndpointer(), [[0.002, 100], [0.09, 1500], [0.002, 2000]]);
  assert.deepEqual(seen.map(([signal]) => signal), ["waiting", "speaking", "end"]);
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
