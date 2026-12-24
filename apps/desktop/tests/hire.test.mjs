import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";

const load = (path) => {
  const module = { exports: {} };
  const code = ts.transpileModule(readFileSync(new URL(path, import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  vm.runInNewContext(code, { module, exports: module.exports, require: () => { throw new Error("no imports allowed"); } });
  return module.exports;
};
const hire = load("../src/hire.ts");
const agents = load("../src/agents.ts");
const plain = (value) => JSON.parse(JSON.stringify(value));
const entry = (id, department, on_team = false) => ({ id, name: id, role: "", icon: "", department, pitch: "", duties: [], needs: [], first_jobs: ["Start"],
  rules: ["Habit one", "Habit two"], locked_rules: ["Never send"], can_use: [], tested: [], on_team, member_id: "", member_name: "" });

test("a department shows its people, those not yet hired first", () => {
  const catalog = { departments: [], capabilities: [], employees: [entry("kiran", "accounts", true), entry("priya", "sales"), entry("rohan", "accounts")] };
  assert.deepEqual(plain(hire.shown(catalog, "").map(e => e.id)), ["priya", "rohan", "kiran"]);
  assert.deepEqual(plain(hire.shown(catalog, "accounts").map(e => e.id)), ["rohan", "kiran"]);
});

test("hiring keeps every habit by default and sends the owner's own rules one per line", () => {
  const priya = entry("priya", "sales");
  const choice = { ...hire.defaultChoice(priya), own: "- Reply in Hindi\n\n• Reply in Hindi\nCC me above 50k" };
  assert.deepEqual(plain(hire.hireRequest(priya, choice)), { action: "hire", template: "priya", name: "priya", keep_rules: ["Habit one", "Habit two"],
    own_rules: ["Reply in Hindi", "CC me above 50k"], can_use: [] });
});

test("a name already on the team, a blank name or a long rule stops the hire with a reason", () => {
  const choice = hire.defaultChoice(entry("Priya", "sales"));
  assert.equal(hire.choiceProblem(choice, ["Kiran"]), "");
  assert.match(hire.choiceProblem(choice, ["priya "]), /already someone called/);
  assert.match(hire.choiceProblem({ ...choice, name: " " }, []), /name/);
  assert.match(hire.choiceProblem({ ...choice, own: "x".repeat(201) }, []), /200/);
});

test("what an employee can use reads plainly, and old employees keep everything", () => {
  assert.equal(hire.canUseLine([]), "Files and documents only");
  assert.equal(hire.canUseLine(["screen", "browser"]), "Files and documents, Smara's browser, your own browser and apps");
  assert.match(hire.canUseLine(undefined), /everything/);
  assert.equal(hire.canUseLine(["accounts"]), "Files and documents, your connected apps");
});

test("a chat of a limited employee starts without their missing tools; others get no extra settings", () => {
  assert.deepEqual(plain(agents.chatConfigFor({ engine_config: { "mcp_servers.smara_computer.enabled": false } })), { "mcp_servers.smara_computer.enabled": false });
  assert.equal(agents.chatConfigFor({ engine_config: {} }), undefined);
  assert.equal(agents.chatConfigFor(undefined), undefined);
});

test("the page says it is loading or failed instead of looking empty", () => {
  assert.equal(hire.listState(hire.EMPTY_CATALOG, ""), "loading");
  assert.equal(hire.listState(hire.EMPTY_CATALOG, "Settings worker failed"), "failed");
  assert.equal(hire.listState({ ...hire.EMPTY_CATALOG, employees: [{}] }, ""), "");
});

test("a kept list is reused only for the same team", () => {
  const team = [{ id: "a1", name: "Neha" }];
  assert.equal(hire.teamKey(team), hire.teamKey([{ id: "a1", name: "Neha" }]));
  assert.notEqual(hire.teamKey(team), hire.teamKey([{ id: "a1", name: "Asha" }]));
  assert.notEqual(hire.teamKey(team), hire.teamKey([]));
});

test("the Voice button is as wide as its word, not a round icon button", () => {
  const css = readFileSync(new URL("../src/ui/simple.css", import.meta.url), "utf8");
  assert.match(css, /\.composer-toolbar \.voice-mode-toggle \{ width: auto;/);
});
