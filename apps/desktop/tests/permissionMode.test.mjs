import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";

function load(path, imports = () => assert.fail("no imports expected")) {
  const module = { exports: {} };
  vm.runInNewContext(ts.transpileModule(readFileSync(new URL(path, import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText,
  { module, exports: module.exports, require: imports });
  return module.exports;
}
const modes = load("../src/permissionMode.ts");
const settings = load("../src/settingsModel.ts");

test("each mode starts a message with both an approval rule and a sandbox, so leaving Plan restores writing", () => {
  assert.deepEqual(JSON.parse(JSON.stringify(modes.turnOverrides("ask"))), { approvalPolicy: "untrusted", sandboxPolicy: { type: "workspaceWrite" } });
  assert.deepEqual(JSON.parse(JSON.stringify(modes.turnOverrides("normal"))), { approvalPolicy: "on-request", sandboxPolicy: { type: "workspaceWrite" } });
  assert.deepEqual(JSON.parse(JSON.stringify(modes.turnOverrides("plan"))), { approvalPolicy: "on-request", sandboxPolicy: { type: "readOnly" } });
});

test("Plan only says No to every change request but still lets the owner answer questions", () => {
  for (const method of ["item/commandExecution/requestApproval", "item/fileChange/requestApproval", "item/permissions/requestApproval"]) {
    assert.equal(modes.planDeclines("plan", method, {}), true);
    assert.equal(modes.planDeclines("normal", method, {}), false);
    assert.equal(modes.planDeclines("ask", method, {}), false);
  }
  assert.equal(modes.planDeclines("plan", "mcpServer/elicitation/request", { _meta: { codex_approval_kind: "mcp_tool_call" } }), true);
  assert.equal(modes.planDeclines("plan", "mcpServer/elicitation/request", { _meta: {} }), false);         // a real form is not an action
  assert.equal(modes.planDeclines("plan", "item/tool/requestUserInput", {}), false);
});

test("Look only still shows the card for a step that only looks, and tells Smara the truth when it stops one", () => {
  // 30 Dec 2026: "open my Instagram page" in Look only was refused in 0 ms with no card, and Smara told the owner they had said No.
  const looks = { _meta: { codex_approval_kind: "mcp_tool_call", smara_looks: true } };
  assert.equal(modes.planDeclines("plan", "mcpServer/elicitation/request", looks), false);
  assert.equal(modes.planDeclines("plan", "mcpServer/elicitation/request", { _meta: { codex_approval_kind: "mcp_tool_call", smara_looks: "yes" } }), true);
  assert.match(modes.LOOK_ONLY_REASON, /Look only/);
  assert.match(modes.LOOK_ONLY_REASON, /did not refuse/);
  assert.match(modes.LOOK_ONLY_REASON, /Auto/);
});

test("the browser helper is told the mode as a plain request, one of the three names", () => {
  for (const mode of ["ask", "normal", "plan"]) assert.deepEqual(JSON.parse(JSON.stringify(modes.engineModeRequest(mode))), { operation: "browser_control", action: "mode", mode });
  assert.ok(modes.MODES.every(item => item.note.length > 20));
});

test("the saved mode survives a restart; anything unreadable falls back to Normal", () => {
  const store = new Map();
  const storage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
  assert.equal(modes.loadMode(storage), "normal");
  modes.saveMode(storage, "plan");
  assert.equal(modes.loadMode(storage), "plan");
  store.set("smara.permissionMode", "everything");
  assert.equal(modes.loadMode(storage), "normal");
  assert.equal(modes.loadMode({ getItem() { throw new Error("blocked"); } }), "normal");
  assert.equal(modes.loadMode(undefined), "normal");
});

test("your own API key needs a model that reads at least a million tokens", () => {
  assert.equal(settings.BYOK_MIN_CONTEXT, 1_000_000);
  assert.equal(settings.longContext("1000000"), true);
  assert.equal(settings.longContext(2_000_000), true);
  assert.equal(settings.longContext("131072"), false);
  assert.equal(settings.longContext(""), false);
  assert.equal(settings.longContext(null), false);
});

test("only the profile sign-in installs counts as Smara's own model", () => {
  assert.equal(settings.isSmaraModel({ id: "smara", provider: "smara" }), true);
  assert.equal(settings.isSmaraModel({ id: "smara", provider: "openai" }), false);
  assert.equal(settings.isSmaraModel({ id: "gemini", provider: "smara" }), false);
});

test("the Memory page says in one line whether memory is on and how", () => {
  const { memoryLine } = load("../src/NativeMemorySettings.tsx", name => {
    if (name === "react") return { useState: v => [v, () => {}], useEffect: () => {} };
    if (name === "react/jsx-runtime") return { jsx: () => null, jsxs: () => null };
    if (name === "./nativeApi") return {};
    return assert.fail(name);
  });
  assert.deepEqual({ ...memoryLine({ via: "smara", account: { signed_in: true, on: true, shop: "" } }) }, { on: true, text: "On · with your Smara account" });
  assert.equal(memoryLine({ via: "key" }).text, "On · using your own Syntarus key (Advanced)");
  assert.equal(memoryLine({ via: "", account: { signed_in: true, on: false, shop: "" } }).on, false);
  assert.match(memoryLine(undefined).text, /Sign in to Smara/);
});

test("Look only says so above the message box, with Switch to Auto, while Smara or a teammate works", () => {
  // 31 Dec 2026: the PC was left in Look only and a LinkedIn job was refused click after click; the mode menu was locked meanwhile.
  assert.match(modes.lookOnlyNote("plan", true, []), /Look only is on/);
  assert.match(modes.lookOnlyNote("plan", false, ["completed", "running"]), /click, type/);
  assert.match(modes.lookOnlyNote("plan", false, ["awaiting_approval"]), /Look only/);
  assert.equal(modes.lookOnlyNote("plan", false, ["completed", "stopped", "paused"]), "");    // nothing is working: nothing to say
  assert.equal(modes.lookOnlyNote("normal", true, ["running"]), "");
  assert.equal(modes.lookOnlyNote("ask", true, ["running"]), "");
});

test("a mode changed while Smara works says what changes at once and what waits for the next message", () => {
  assert.match(modes.midTurnModeNote("normal"), /^Auto: clicks and typing go ahead now/);
  assert.match(modes.midTurnModeNote("plan"), /^Look only: clicks and typing stop now/);
  assert.match(modes.midTurnModeNote("ask"), /each click asks you now/);
  for (const mode of ["ask", "normal", "plan"]) assert.match(modes.midTurnModeNote(mode), /next message/);
});

test("when Look only stops a step, Smara is told about the button and not to try again", () => {
  assert.match(modes.LOOK_ONLY_REASON, /Switch to Auto/);
  assert.match(modes.LOOK_ONLY_REASON, /Do not try this again/);
});

test("Full auto is a mode of its own that still names what always asks", () => {
  // 31 Dec 2026, the owner: "add a permission mode where it will ask for no permission". They chose that paying or ordering,
  // passwords and codes, and deleting or overwriting their files still ask.
  assert.ok(modes.isMode("full"));
  const full = modes.MODES.find(item => item.id === "full");
  assert.equal(full.label, "Full auto");
  for (const words of [/no cards/, /paying or ordering/, /password, OTP or PIN/, /deleting or overwriting your files/]) assert.match(full.note, words);
  assert.deepEqual(modes.turnOverrides("full"), modes.turnOverrides("normal"));          // the same safe area as Auto
  assert.equal(modes.planDeclines("full", "item/commandExecution/requestApproval", {}), false);
  assert.match(modes.midTurnModeNote("full"), /^Full auto: .*paying, passwords and deleting still ask/);
  assert.equal(modes.lookOnlyNote("full", true, ["running"]), "");
});

test("the owner's own words go to code on this PC, capped, for one chat", () => {
  assert.deepEqual(JSON.parse(JSON.stringify(modes.ownerWordsRequest("t1", "don't ask before sending"))),
    { operation: "browser_control", action: "dont_ask_said", thread_id: "t1", text: "don't ask before sending" });
  assert.equal(modes.ownerWordsRequest("t1", "x".repeat(9000)).text.length, 4000);
  // Only a message about asking makes the trip; an ordinary one goes out at once.
  for (const text of ["don't ask before sending", "bina puche post karo", "no more approvals", "मत पूछो", "ask me again"]) assert.match(text, modes.MENTIONS_ASKING);
  for (const text of ["thanks", "check my LinkedIn feed", "send the invoice"]) assert.doesNotMatch(text, modes.MENTIONS_ASKING);
});
