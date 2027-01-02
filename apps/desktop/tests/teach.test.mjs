import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";
const load = file => {
  const module = { exports: {} };
  const code = ts.transpileModule(readFileSync(new URL(`../src/${file}`, import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  vm.runInNewContext(code, { module, exports: module.exports });
  return module.exports;
};
const t = load("teach.ts");

test("addresses get https and bad ones are caught", () => {
  assert.equal(t.normalizeUrl(" example.com/orders "), "https://example.com/orders");
  assert.equal(t.normalizeUrl("http://a.com"), "http://a.com");
  assert.equal(t.normalizeUrl(""), "");
  assert.equal(t.startProblem("", "kiran"), "Type the website where the job starts.");
  assert.equal(t.startProblem("example.com", ""), "Pick who you are teaching.");
  assert.equal(t.startProblem("nonsense", "kiran"), "Type a website address, like example.com.");
  assert.equal(t.startProblem("example.com", "kiran"), "");
});

const plain = value => JSON.parse(JSON.stringify(value));
const base = { state: "idle", detail: "", start_url: "", steps: [], count: 0 };
const draft = { name: " Export orders ", when_to_use: "When asked", inputs: [{ name: "Month", example: "December" }, { name: " ", example: "x" }], steps: ["Open the page", " "], checks: [], output: "", never: [], by: "ai" };

test("the screen follows the work: say it, show it, check it, try it", () => {
  const click = { n: 0, text: "Click", kind: "click" }, note = { n: 0, text: "Note", kind: "note" };
  assert.equal(t.stageOf(base, false), "say");
  assert.equal(t.stageOf({ ...base, state: "recording" }, false), "show");
  assert.equal(t.stageOf({ ...base, state: "stopped", steps: [click] }, false), "check");
  assert.equal(t.stageOf({ ...base, state: "stopped", steps: [note] }, false), "say", "a note alone shows no job");
  assert.equal(t.stageOf({ ...base, state: "stopped", steps: [click] }, true), "try");
  assert.equal(t.stageOf({ ...base, state: "recording" }, true), "show", "teaching another starts afresh");
  assert.equal(t.clock(65), "1:05"); assert.equal(t.clock(600), "10:00"); assert.equal(t.clock(-1), "0:00");
});

test("a draft is saved without its empty rows, and not without a name or steps", () => {
  assert.deepEqual(plain(t.skillOf(draft)), { name: "Export orders", when_to_use: "When asked", inputs: [{ name: "Month", example: "December" }], steps: ["Open the page"], checks: [], output: "", never: [] });
  assert.equal(t.saveProblem(draft), "");
  assert.match(t.saveProblem({ ...draft, name: " " }), /name/);
  assert.match(t.saveProblem({ ...draft, steps: [" "] }), /one step/);
  assert.deepEqual(plain(t.linesOf("a\r\n\n b ")), ["a", "b"]);
});

test("a try-out carries this time's values and always stops before anything that goes out", () => {
  const text = t.tryDetails([{ name: "Month", example: "December" }, { name: "City", example: "" }], { Month: "January" });
  assert.match(text, /^Month: January\nCity: not given, ask me\n/);
  assert.match(text, /stop and ask before anything that sends, pays, deletes or submits/);
});
