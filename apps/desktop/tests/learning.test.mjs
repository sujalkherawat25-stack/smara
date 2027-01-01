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
const { skillOffer, skillStory, SKILL_OFFER_MESSAGE, MIN_STEPS_FOR_OFFER, usingSkillLine } = load("learning.ts");
const { displayItem, splitSkillBlock } = load("nativeView.ts");
const { GALLERY, roleOrDefault, DEFAULT_ROLE } = load("gallery.ts");
const plain = value => JSON.parse(JSON.stringify(value));

const user = (text, extra = {}) => ({ id: "u" + text, kind: "user", text, ...extra });
const said = text => ({ id: "a" + text, kind: "assistant", text });
const step = (n, extra = {}) => ({ id: "s" + n, kind: "commandExecution", text: "", status: "completed", ...extra });

test("a job with several real steps and a finished answer is offered for saving, once it is not busy", () => {
  const items = [user("Make the GST summary"), step(1), step(2), step(3), step(4), said("Done, the file is ready")];
  assert.deepEqual(plain(skillOffer(items, false)), { key: "aDone, the file is ready", steps: 4 });
  assert.equal(skillOffer(items, true), null);                                           // still working
  assert.equal(skillOffer(items.slice(0, -1), false), null);                              // no answer yet
});

test("a quick answer, failed steps and bookkeeping tools do not count as a job worth saving", () => {
  assert.equal(skillOffer([user("hi"), step(1), step(2), said("ok")], false), null);
  assert.equal(MIN_STEPS_FOR_OFFER, 4);
  const failed = [user("x"), step(1), step(2, { status: "failed" }), step(3, { status: "failed" }), step(4, { status: "failed" }), said("could not")];
  assert.equal(skillOffer(failed, false), null);
  const team = [user("x"), ...[1, 2, 3, 4].map(n => ({ id: "t" + n, kind: "mcpToolCall", tool: "team_list", text: "", status: "completed" })), said("ok")];
  assert.equal(skillOffer(team, false), null);
});

test("nothing is offered when a skill is already in play or the owner just asked to save one", () => {
  const steps = [1, 2, 3, 4].map(step);
  assert.equal(skillOffer([user("do it", { skill: "Monthly GST summary" }), ...steps, said("done")], false), null);
  assert.equal(skillOffer([user(SKILL_OFFER_MESSAGE), ...steps, said("saved")], false), null);
  assert.equal(skillOffer([user("go"), ...steps, { id: "k", kind: "mcpToolCall", tool: "skill_save", text: "", status: "completed" }, said("saved")], false), null);
  assert.equal(skillOffer([user("go"), ...steps, { id: "p", kind: "mcpToolCall", tool: "job_plan", text: "", status: "completed" }, said("planned")], false), null);
});

test("only the latest job counts, not the steps of earlier ones", () => {
  const old = [user("old"), ...[1, 2, 3, 4, 5].map(n => step("o" + n)), said("old done")];
  assert.equal(skillOffer([...old, user("new"), step("n1"), said("new done")], false), null);
});

test("a matched skill's hidden block becomes a chip and never shows in the message", () => {
  const sent = 'Make the summary for November\n\n<smara-skill name="Monthly GST summary" version="2">\nFollow these steps.\n1. Read the file\n</smara-skill>';
  assert.deepEqual(plain(splitSkillBlock(sent)), { text: "Make the summary for November", skill: "Monthly GST summary" });
  assert.deepEqual(plain(splitSkillBlock("Just a message")), { text: "Just a message" });
  const shown = displayItem({ id: "m1", type: "userMessage", content: [{ type: "text", text: sent }] });
  assert.equal(shown.text, "Make the summary for November");
  assert.equal(shown.skill, "Monthly GST summary");
  assert.equal(usingSkillLine("Monthly GST summary"), "Using your skill: Monthly GST summary");
});

test("a finished job_plan call carries its plan id, and a refused one does not", () => {
  const ok = displayItem({ id: "t1", type: "mcpToolCall", tool: "job_plan", status: "completed", arguments: { title: "x" }, result: { content: [{ type: "text", text: JSON.stringify({ plan_id: "ab12cd34ef56", title: "x" }) }] } });
  assert.equal(ok.plan, "ab12cd34ef56"); assert.equal(ok.tool, "job_plan");
  assert.match(ok.text, /^Planned a job/);
  const refused = displayItem({ id: "t2", type: "mcpToolCall", tool: "job_plan", status: "failed", error: { message: "Team change refused: A plan has 2 to 8 parts." } });
  assert.equal(refused.plan, undefined);
  const evil = displayItem({ id: "t3", type: "mcpToolCall", tool: "job_plan", status: "completed", result: { content: [{ type: "text", text: JSON.stringify({ plan_id: "../../x" }) }] } });
  assert.equal(evil.plan, undefined);
});

test("what a skill has done is said in plain words", () => {
  assert.equal(skillStory({ uses: 0, version: 1 }), "Not used yet");
  assert.equal(skillStory({ uses: 1, successes: 1, version: 1 }), "Used 1 time · finished without trouble 1 time");
  assert.equal(skillStory({ uses: 5, successes: 4, version: 3 }), "Used 5 times · finished without trouble 4 times · improved 2 times after your corrections");
  assert.equal(skillStory({ uses: 2, version: 2 }), "Used 2 times · improved 1 time after your corrections");
});

test("the gallery has jobs for each kind of work, a safe default, and no engine words", () => {
  assert.ok(GALLERY.length >= 4 && GALLERY.every(role => role.jobs.length >= 3));
  assert.equal(roleOrDefault("nope"), DEFAULT_ROLE); assert.equal(roleOrDefault("accounts"), "accounts"); assert.equal(roleOrDefault(null), DEFAULT_ROLE);
  const words = GALLERY.flatMap(role => [role.label, ...role.jobs]).join(" ");
  assert.doesNotMatch(words, /\b(model|MCP|token|thread|sandbox|API|prompt|JSON)\b/i);
});

test("the note the app adds when Look only stops a step shows as a quiet line, not as the owner's words", () => {
  const { APP_NOTE } = load("nativeView.ts");
  const note = displayItem({ id: "n1", type: "userMessage", content: [{ type: "text", text: APP_NOTE + "Not run: the owner has Smara in Look only mode." }] });
  assert.deepEqual(plain(note), { id: "n1", kind: "separator", text: "Look only stopped a step" });
  const owner = displayItem({ id: "n2", type: "userMessage", content: [{ type: "text", text: "Smara app note: please check this" }] });
  assert.equal(owner.kind, "user");
});

test("a job's answer shows without the engine's record after it; a message that is only the record becomes its summary", () => {
  const record = '{"decision":"ready_for_review","summary":"Do not pay GTP/26-27/8841: 80 over-billed, rate 108 vs 96.","plan":["Read bill"],"claims":[{"claim":"x","quote":"{not json"}]}';
  const answer = "Do not pay: two problems on the same line.\n\nRate above the order: Rs 108 vs Rs 96.";
  const mixed = displayItem({ type: "agentMessage", id: "m1", text: `${answer}\n\n${record}` });
  assert.equal(mixed.text, answer); assert.equal(mixed.report, undefined);
  const fenced = displayItem({ type: "agentMessage", id: "m2", text: `${answer}\n\`\`\`json\n${record}\n\`\`\`` });
  assert.equal(fenced.text, answer);
  const only = displayItem({ type: "agentMessage", id: "m3", text: record });
  assert.equal(only.text, "Do not pay GTP/26-27/8841: 80 over-billed, rate 108 vs 96."); assert.equal(only.report, true);
  // An answer that merely shows some JSON (no decision and summary) is left as it is.
  const shown = 'The file has one row:\n{"party":"Narmada Agro","pending":60000}';
  assert.equal(displayItem({ type: "agentMessage", id: "m4", text: shown }).text, shown);
});
