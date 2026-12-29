import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";
const module = { exports: {} };
const code = ts.transpileModule(readFileSync(new URL("../src/team.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
vm.runInNewContext(code, { module, exports: module.exports });
const t = module.exports;
const goal = (agent, state, objective, sandbox = "read-only", lease = null) => ({ id: objective, state, lease, spec: { agent_id: agent, objective, sandbox } });

test("Smara is the manager and is listed first; everyone else is the team", () => {
  const roster = { roster: [{ id: "kiran", name: "Kiran" }, { id: "smara", name: "Munshi" }, { id: "meera", name: "Meera" }], default: "smara", assignments: {} };
  const { manager, employees } = t.splitRoster(roster);
  assert.equal(manager.name, "Munshi");
  assert.equal(JSON.stringify(employees.map(e => e.id)), JSON.stringify(["kiran", "meera"]));
});

test("status says who needs the owner first, then who is working, then the last chat", () => {
  const goals = [goal("meera", "running", "Sort today's inbox"), goal("kiran", "awaiting_approval", "Post the day book"), goal("rohan", "completed", "Old job")];
  assert.equal(t.memberStatus("kiran", goals, "Totals", "Accounts").tone, "needs");
  assert.match(t.memberStatus("kiran", goals, "", "").text, /^Needs you · Post the day book/);
  assert.equal(t.memberStatus("meera", goals, "", "").text, "Working · Sort today's inbox");
  assert.equal(t.memberStatus("rohan", goals, "Reminder for Sharma", "Dues").text, "Reminder for Sharma");
  assert.equal(t.memberStatus("nisha", goals, "", "Documents").text, "Ready for work");
  assert.equal(t.memberStatus("smara", [goal("", "queued", "Plan the week")], "", "").text, "Up next · Plan the week");
});

test("a phone task that already reported to the phone does not say Needs you on the PC", () => {
  const reported = { ...goal("", "blocked", "Update the email draft"), spec: { objective: "Update the email draft", from_phone: true } };
  assert.equal(t.memberStatus("smara", [reported], "Last chat", "").text, "Last chat");
  const running = { ...reported, state: "running" };
  assert.equal(t.memberStatus("smara", [running], "", "").text, "Working · Update the email draft");
});

test("only a task that edits project files keeps the chat from sending", () => {
  assert.equal(t.blocksChat([goal("meera", "running", "Read mail", "read-only", "lease")]), false);
  assert.equal(t.blocksChat([goal("kiran", "running", "Fix the sheet", "workspace-write", "lease")]), true);
  assert.equal(t.blocksChat([goal("kiran", "queued", "Fix the sheet", "workspace-write", null)]), false);
});

test("job text and standing rules split the same way the team tool saves them", () => {
  const { job, rules } = t.splitJob("You read the inbox.\n\nStanding rules from the owner:\n- Always cc me.\n- Never reply to spam.");
  assert.equal(job, "You read the inbox.");
  assert.equal(JSON.stringify(rules), JSON.stringify(["Always cc me.", "Never reply to spam."]));
  assert.equal(t.splitJob("Just a job").rules.length, 0);
  const python = readFileSync(new URL("../../../src/smara/native_team.py", import.meta.url), "utf8");
  assert.match(python, new RegExp(`RULES_HEADING = "${t.RULES_HEADING}"`));
  assert.equal(t.initials("Meera Shah"), "MS");
  assert.equal(t.initials("kiran"), "K");
});

test("Hire opens Smara's chat with the starter text, so the job is explained in chat", () => {
  const app = readFileSync(new URL("../src/NativeApp.tsx", import.meta.url), "utf8");
  assert.match(app, /const hireInChat = \(\) => \{\r?\n\s+setSelectedAgent\(MANAGER_ID\)/);
  assert.match(app, /setDraft\(HIRE_STARTER\)/);
  assert.match(app, />\+ Hire<\/button>/);
  assert.equal(t.HIRE_STARTER, "I want to hire someone to ");
});

test("routines are listed under their own employee, with a plain status line", () => {
  const mine = { id: "a", name: "Kiran: Check Tally for unpaid invoices", enabled: 1, runs: 2, max_runs: 30, due: 0, interval: 86400, spec: { agent_id: "kiran" }, goal_state: "completed" };
  const other = { ...mine, id: "b", spec: { agent_id: "meera" } };
  const manager = { ...mine, id: "c", spec: {} };
  assert.deepEqual(t.routinesFor([mine, other, manager], "kiran").map(r => r.id), ["a"]);
  assert.deepEqual(t.routinesFor([mine, other, manager], "smara").map(r => r.id), ["c"]);
  assert.match(t.routineLine(mine), /^Check Tally for unpaid invoices · every day · next .* · 2\/30 runs$/);
  assert.match(t.routineLine({ ...mine, enabled: 0 }), /paused/);
  assert.match(t.routineLine({ ...mine, goal_state: "awaiting_approval" }), /waiting for your OK/);
  assert.match(t.routineLine({ ...mine, goal_state: "ready_for_review" }), /next /);
});

test("a weekly routine on a set day shows the day and time; an older weekly one still says every week", () => {
  const weekly = { id: "w", name: "Kiran: Send last week's sales summary", enabled: 1, runs: 0, max_runs: 30, due: 0, interval: 7 * 86400, spec: { agent_id: "kiran" } };
  assert.match(t.routineLine({ ...weekly, weekday: 0, clock: "09:00" }), /^Send last week's sales summary · every Monday at 09:00 · next /);
  assert.match(t.routineLine({ ...weekly, weekday: null, clock: null }), / · every week · next /);
  assert.match(t.routineLine(weekly), / · every week · next /);
});

test("a one-time reminder says once and its date, never every day", () => {
  const once = { id: "o", name: "Kiran: Remind me to call the supplier", enabled: 1, runs: 0, max_runs: 1, due: new Date(2026, 11, 18, 9, 0).getTime() / 1000, interval: 86400 };
  assert.match(t.routineLine(once), /^Remind me to call the supplier · once · on .*18.*$/);
  assert.doesNotMatch(t.routineLine(once), /every day/);
  assert.match(t.routineLine({ ...once, runs: 1, goal_state: "completed" }), /· once · done$/);
  assert.match(t.routineLine({ ...once, runs: 1, goal_state: "ready_for_review" }), /report waiting for you/);
});

test("new hires are found, unchanged rosters are not redrawn, and only team-changing tools trigger a refresh", () => {
  assert.deepEqual(t.newMembers(["smara", "kiran"], ["smara", "kiran", "zoya-1a2b3c"]), ["zoya-1a2b3c"]);
  assert.deepEqual(t.newMembers(["smara", "kiran"], ["smara"]), []);
  const r = { default: "smara", assignments: {}, roster: [{ id: "smara", name: "Smara", role: "Manager", icon: "S", instructions: "x", preset: true }] };
  assert.equal(t.sameRoster(r, JSON.parse(JSON.stringify(r))), true);
  assert.equal(t.sameRoster(r, { ...r, roster: [{ ...r.roster[0], name: "Asha" }] }), false);
  assert.equal(t.changesTeam({ type: "mcpToolCall", tool: "team_hire" }), true);
  assert.equal(t.changesTeam({ type: "mcpToolCall", tool: "team_remove" }), true);
  assert.equal(t.changesTeam({ type: "mcpToolCall", tool: "team_list" }), false);
  assert.equal(t.changesTeam({ type: "commandExecution", tool: "team_hire" }), false);
});

test("the sidebar re-reads the team after a team change, after each reply and on window focus", () => {
  const app = readFileSync(new URL("../src/NativeApp.tsx", import.meta.url), "utf8");
  assert.match(app, /nativeSettings\("agents", \{ action: "list" \}\)/);
  assert.match(app, /changesTeam\(item\)\) refreshTeam\(\)/);
  assert.match(app, /window\.addEventListener\("focus", focus\)/);
  assert.match(app, /member-new/);
  assert.match(app, /manager \? "S" : initials\(agent\.name\)/);
});

test("the Browser & computer page says what is on now and sends permission to the chat", async () => {
  const ts = (await import("typescript")).default;
  const mod = { exports: {} };
  vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../src/access.ts", import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { module: mod, exports: mod.exports });
  const now = Date.UTC(2026, 10, 19, 10, 0, 0);
  const off = mod.exports.accessLine(null, now);
  assert.equal(off.on, false);
  assert.match(off.detail, /asks you in the chat/);
  const on = mod.exports.accessLine({ selected: { expires: (now + 24 * 60000) / 1000, target: { title: "Chrome, TallyPrime" } }, control: { paused: false } }, now);
  assert.equal(on.on, true);
  assert.equal(on.title, "Allowed: Chrome, TallyPrime");
  assert.match(on.detail, /^Ends in 24 minutes/);
  assert.match(mod.exports.accessLine({ selected: { expires: (now + 60000) / 1000 }, control: { paused: true } }, now).title, /Paused/);
  assert.equal(mod.exports.accessLine({ selected: { expires: (now - 1000) / 1000 } }, now).on, false);
  const settings = readFileSync(new URL("../src/NativeSettings.tsx", import.meta.url), "utf8");
  assert.match(settings, /<AccessNow workspace=/);
  assert.match(settings, /<details className="set-advanced">/);
});

test("the job panel marks a watch and its short interval", () => {
  const line = t.routineLine({ id: "w", name: "Kiran: Check the Gmail inbox", enabled: 1, runs: 2, max_runs: 96, due: 4102444800, interval: 900, watch: 1, goal_state: "completed" });
  assert.match(line, /^Watch: Check the Gmail inbox · every 15 min/);
});
