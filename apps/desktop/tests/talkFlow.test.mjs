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
const { createEndpointer, rmsLevel, talkLabel, talkHint, spokenApproval, talkProgress, knownIds, loadTalkConsent, saveTalkConsent, TALK_TURN_LIMIT_MS, TALK_IDLE_MS } = module.exports;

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

test("a sentence followed by a pause ends the turn about a second after the speaker stops", () => {
  const seen = run(createEndpointer(), [[0.004, 400], [0.08, 2000], [0.003, 3000]]);
  assert.deepEqual(seen.map(([signal]) => signal), ["waiting", "speaking", "end"]);
  const ended = seen.at(-1)[1];
  assert.ok(ended >= 2400 + 1100 && ended <= 2400 + 1250, `ended at ${ended}`);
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
