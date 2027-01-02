import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";
const module = { exports: {} };
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../src/liveBrowser.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { module, exports: module.exports });
const { liveBrowsers, pagesOpened, pointIn, keyed, queued } = module.exports;
const plain = value => JSON.parse(JSON.stringify(value));
const press = (key, more = {}) => plain(keyed({ key, ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, ...more }));

test("only running browsers that can be shown are listed", () => {
  assert.deepEqual(plain(liveBrowsers({ sessions: [{ id: "a", live: true }, { id: "b" }, { id: "c", live: true, stopped: true }, { id: "d", live: true, alive: false }, { id: "e", live: true, alive: true }] })), ["a", "e"]);
  assert.deepEqual(plain(liveBrowsers(null)), []);
  assert.equal(pagesOpened([{ kind: "mcpToolCall", text: "Browser · open" }, { kind: "agentMessage", text: "Browser · open" }, { kind: "mcpToolCall", text: "Browser · open", status: "failed" }]), 1);
});

test("a click lands on the same part of the page, whatever size the picture is", () => {
  assert.deepEqual(plain(pointIn({ left: 100, top: 50, width: 640, height: 360 }, 420, 230)), { x: 0.5, y: 0.5 });
  assert.deepEqual(plain(pointIn({ left: 0, top: 0, width: 10, height: 0 }, 99, 5)), { x: 1, y: 0 });
});

test("typing, editing keys and AltGr signs reach the page; other shortcuts do not", () => {
  assert.deepEqual(press("a"), { kind: "text", text: "a" });
  assert.deepEqual(press("@", { ctrlKey: true, altKey: true, altGraph: true }), { kind: "text", text: "@" });
  assert.deepEqual(press("Tab", { shiftKey: true }), { kind: "key", key: "Shift+Tab" });
  assert.deepEqual(press("a", { ctrlKey: true }), { kind: "key", key: "Control+a" });
  assert.equal(press("v", { ctrlKey: true }), null);
  assert.equal(press("F5"), null);
});

test("fast typing joins up and keeps its order around other keys", () => {
  const line = [{ kind: "text", text: "1" }, { kind: "text", text: "2" }, { kind: "key", key: "Enter" }, { kind: "text", text: "3" }].reduce((all, next) => queued(all, next), []);
  assert.deepEqual(plain(line), [{ kind: "text", text: "12" }, { kind: "key", key: "Enter" }, { kind: "text", text: "3" }]);
});
