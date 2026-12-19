import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";
const module = { exports: {} };
const code = ts.transpileModule(readFileSync(new URL("../src/handoff.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
vm.runInNewContext(code, { module, exports: module.exports });
const { handoffsAsked, waitingBrowsers } = module.exports;
const plain = value => JSON.parse(JSON.stringify(value));

test("only a hand-over in this chat makes the app look for a waiting browser", () => {
  const rows = [{ kind: "mcpToolCall", text: "Browser · handoff\n\n{...}" }, { kind: "mcpToolCall", text: "Browser · open" },
    { kind: "agentMessage", text: "Browser · handoff" }, { kind: "mcpToolCall", text: "Browser · handoff", status: "failed" }];
  assert.equal(handoffsAsked(rows), 1);
  assert.equal(handoffsAsked([]), 0);
});

test("Resume is offered only for a browser that is paused and still running", () => {
  const sessions = [{ id: "a", paused: true, alive: true }, { id: "b", paused: false }, { id: "c", paused: true, alive: false },
    { id: "d", paused: true, stopped: true }];
  assert.deepEqual(plain(waitingBrowsers({ sessions })), ["a"]);
  assert.deepEqual(plain(waitingBrowsers(null)), []);
});
