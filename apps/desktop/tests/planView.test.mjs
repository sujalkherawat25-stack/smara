import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";
const load = file => {
  const module = { exports: {} };
  const code = ts.transpileModule(readFileSync(new URL(`../src/${file}`, import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  vm.runInNewContext(code, { module, exports: module.exports, require: () => ({}) });
  return module.exports;
};
const { planProgress } = load("planView.ts");
const { plainError } = load("plainError.ts");
const { groupTranscript } = load("toolCards.ts");
const plain = value => JSON.parse(JSON.stringify(value));

const part = (id, state, spec = {}, extra = {}) => ({ id, state, lease: null, detail: "", spec: { objective: "Do " + id, plan: "p1", plan_title: "October books", part_title: "Part " + id, after: [], ...spec }, checkpoint: {}, ...extra });
const goals = (...list) => list;

test("a plan shows each part in plain words, what waits for what, and how many are done", () => {
  const view = planProgress(goals(part("a", "completed"), part("b", "running"), part("c", "queued", { after: ["a", "b"] }), part("z", "running", { plan: "other" })), "p1");
  assert.equal(view.title, "October books"); assert.equal(view.total, 3); assert.equal(view.done, 1); assert.equal(view.headline, "1 of 3 done");
  assert.deepEqual(plain(view.parts.map(p => [p.title, p.tone, p.words])), [["Part a", "done", "Done"], ["Part b", "working", "Working on it"], ["Part c", "waiting", "Waits for Part b"]]);
  assert.equal(view.open, true); assert.equal(view.finished, false); assert.equal(planProgress(goals(), "p1"), null);
});

test("parts that need the owner or hit a problem are said plainly, and a problem can be tried again", () => {
  const view = planProgress(goals(part("a", "awaiting_approval"), part("b", "blocked"), part("c", "blocked", {}, { lease: "x" })), "p1");
  assert.equal(view.needsYou, true); assert.equal(view.headline, "Needs you");
  assert.equal(view.parts[0].words, "Waiting for your OK");
  assert.deepEqual(plain(view.parts.slice(1).map(p => [p.tone, p.words, p.canRetry])), [["problem", "This part could not finish. Try it again?", true], ["problem", "This part could not finish. Try it again?", false]]);
});

test("when every part is done the combined answer is the last step's report, and with a single last part that part is the answer", () => {
  const withAnswer = planProgress(goals(part("a", "completed"), part("b", "ready_for_review"),
    part("c", "ready_for_review", { answer: true, after: ["a", "b"], part_title: "Put it together" }, { checkpoint: { summary: "Total tax due is 12,400" } })), "p1");
  assert.equal(withAnswer.finished, true); assert.equal(withAnswer.headline, "All done"); assert.equal(withAnswer.answer, "Total tax due is 12,400");
  assert.equal(withAnswer.parts.at(-1).title, "Put it together"); assert.equal(withAnswer.open, false);
  const chain = planProgress(goals(part("a", "completed"), part("b", "completed", { after: ["a"] }, { checkpoint: { summary: "The chain's answer" } })), "p1");
  assert.equal(chain.answer, "The chain's answer");
  const early = planProgress(goals(part("a", "completed", {}, { checkpoint: { summary: "half" } }), part("b", "running")), "p1");
  assert.equal(early.answer, "");                                                        // nothing is shown as the answer until everything is done
});

test("a stopped job says so and offers no Stop", () => {
  const view = planProgress(goals(part("a", "completed"), part("b", "stopped")), "p1");
  assert.equal(view.stopped, true); assert.equal(view.headline, "Stopped"); assert.equal(view.open, false);
});

test("errors become one plain sentence and one fix; the exact message stays as details", () => {
  const cases = [
    ["stream disconnected before completion: Incomplete response returned, reason: max_output_tokens", /ran out of room/, "again"],
    ["This conversation filled the model's context window.", /too long/, "newchat"],
    ["HTTP 401 Unauthorized: invalid api key", /sign in to the AI service/, "settings"],
    ["unexpected status 401 Unauthorized: This PC is signed out of your Smara account, so Smara's own model cannot answer. Sign in again.", /signed out of your Smara account/, "signin"],
    ["429 Too Many Requests", /busy/, "again"],
    ["request timed out after 120s", /too long/, "again"],
    ["error sending request: connection refused (os error 10061)", /reach the internet/, "again"],
    ["Native runtime stopped", /lost its connection/, "reconnect"],
    ["insufficient_quota: you exceeded your current quota", /balance is used up/, "settings"],
  ];
  for (const [raw, text, fix] of cases) {
    const out = plainError(raw);
    assert.match(out.text, text, raw); assert.equal(out.fix, fix, raw); assert.ok(out.fixLabel, raw); assert.equal(out.details.length > 0, true);
    assert.doesNotMatch(out.text, /\b(model|token|MCP|thread|sandbox|runtime|HTTP|stream)\b/i, raw);
  }
});

test("a short message the app wrote is kept; a raw dump becomes one calm sentence with Try again", () => {
  const own = plainError("Add the goal prompt after /goal.");
  assert.deepEqual(plain(own), { text: "Add the goal prompt after /goal.", fix: "none", fixLabel: "", details: "" });
  const raw = plainError('thread/start failed: {"code":-32603,"message":"boom","data":{"at":"core::x"}}');
  assert.equal(raw.text, "Something went wrong on this PC."); assert.equal(raw.fix, "again"); assert.match(raw.details, /boom/);
});

test("a split job's progress card sits on its own, never folded into a group of tool steps", () => {
  const tool = (id, extra = {}) => ({ id, kind: "mcpToolCall", text: "x", status: "completed", ...extra });
  const segments = groupTranscript([tool("a"), tool("b"), tool("p", { plan: "p1" }), tool("c"), tool("d")]);
  assert.deepEqual(plain(segments.map(s => s.type + ":" + (s.item ? s.item.id : s.items.map(i => i.id).join("+")))), ["group:a+b", "item:p", "group:c+d"]);
});
