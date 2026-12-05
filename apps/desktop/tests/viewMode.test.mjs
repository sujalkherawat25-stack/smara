import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";

const module = { exports: {} };
const code = ts.transpileModule(readFileSync(new URL("../src/viewMode.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
vm.runInNewContext(code, { module, exports: module.exports });
const { loadAdvanced, saveAdvanced, showAdvanced, showModelPicker } = module.exports;
const included = { id: "smara", provider: "smara" }, own = { id: "gemini", provider: "google" };

test("someone who only uses Smara's own model gets the simple view; an own model keeps the controls", () => {
  assert.equal(showAdvanced(null, []), false);
  assert.equal(showAdvanced(null, [included]), false);
  assert.equal(showAdvanced(null, [included, own]), true);
  assert.equal(showAdvanced(false, [included, own]), false, "the owner's choice wins");
  assert.equal(showAdvanced(true, [included]), true);
});

test("the model picker never leaves the owner without a model", () => {
  assert.equal(showModelPicker(false, "smara", [included]), false);
  assert.equal(showModelPicker(false, "", [included]), true);
  assert.equal(showModelPicker(false, "gone", [included]), true);
  assert.equal(showModelPicker(false, "", []), false, "nothing to pick before signing in");
  assert.equal(showModelPicker(true, "smara", [included]), true);
});

test("the choice is remembered, and blocked storage is harmless", () => {
  const saved = new Map(), storage = { getItem: key => saved.get(key) ?? null, setItem: (key, value) => saved.set(key, value) };
  assert.equal(loadAdvanced(storage), null);
  saveAdvanced(storage, false); assert.equal(loadAdvanced(storage), false);
  saveAdvanced(storage, true); assert.equal(loadAdvanced(storage), true);
  const blocked = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } };
  assert.equal(loadAdvanced(blocked), null); saveAdvanced(blocked, true);
});
