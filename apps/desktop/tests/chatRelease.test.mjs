import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";

const load = () => {
  const module = { exports: {} };
  const code = ts.transpileModule(readFileSync(new URL("../src/chatRelease.ts", import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  vm.runInNewContext(code, { module, exports: module.exports, require: name => assert.fail(`Unexpected import ${name}`), setTimeout });
  return module.exports;
};

test("a chat is let go only when nothing in it is still running or waiting", () => {
  const { nothingRunning } = load();
  assert.equal(nothingRunning([{ status: "completed" }, {}], false, 0), true);
  assert.equal(nothingRunning([{ status: "inProgress" }], false, 0), false);
  assert.equal(nothingRunning([], true, 0), false);
  assert.equal(nothingRunning([], false, 1), false);
});

test("only the engine's 'chat is closing' refusal is tried again", async () => {
  const { whileClosing } = load();
  const wait = async () => {};
  let tries = 0;
  const opened = await whileClosing(async () => {
    tries += 1;
    if (tries < 3) throw new Error("thread abc is closing; retry thread/resume after the thread is closed");
    return "open";
  }, wait);
  assert.equal(opened, "open");
  assert.equal(tries, 3);

  let other = 0;
  await assert.rejects(whileClosing(async () => { other += 1; throw new Error("thread not found: abc"); }, wait), /not found/);
  assert.equal(other, 1);

  let stuck = 0;
  await assert.rejects(whileClosing(async () => { stuck += 1; throw new Error("thread abc is closing; retry later"); }, wait, 4), /is closing/);
  assert.equal(stuck, 4);
});
