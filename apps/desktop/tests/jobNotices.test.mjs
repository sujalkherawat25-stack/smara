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
const { jobNotices } = load("jobNotices.ts");
const goal = (id, state, extra = {}) => ({ id, state, detail: "", spec: { agent_id: "kiran", objective: "Total the October sales", ...(extra.spec || {}) }, checkpoint: extra.checkpoint || {}, ...extra });
const name = id => (id === "kiran" ? "Kiran" : "Smara");
const plain = value => JSON.parse(JSON.stringify(value));

test("the first look only sets a baseline, so opening the app does not announce old work", () => {
  const out = jobNotices(null, [goal("a", "ready_for_review"), goal("b", "running")], name);
  assert.deepEqual(plain(out.notices), []);
  assert.deepEqual(plain(out.states), { a: "ready_for_review", b: "running" });
});

test("a job that was working and is now done is announced once with its summary", () => {
  const first = jobNotices(null, [goal("a", "running")], name);
  const done = jobNotices(first.states, [goal("a", "ready_for_review", { checkpoint: { summary: "Total sales 4,52,300 for October" } })], name);
  assert.equal(done.notices.length, 1);
  assert.equal(done.notices[0].text, "Kiran finished: Total sales 4,52,300 for October");
  assert.equal(done.notices[0].tone, "done");
  assert.deepEqual(plain(jobNotices(done.states, [goal("a", "ready_for_review")], name).notices), []);      // the same state is not announced again
});

test("blocked and paused jobs ask for attention; stopped and quiet watches say nothing", () => {
  const before = { a: "running", b: "running", c: "running", d: "queued" };
  const out = jobNotices(before, [goal("a", "blocked", { detail: "The portal needs a CAPTCHA" }), goal("b", "paused", { detail: "Budget reached" }),
    goal("c", "stopped"), goal("d", "completed", { checkpoint: { summary: "NOTHING_NEW since 9:00" } })], name);
  assert.deepEqual(plain(out.notices.map(n => [n.tone, n.text])), [["attention", "Kiran needs attention: The portal needs a CAPTCHA"], ["attention", "Kiran's job paused: Budget reached"]]);
});

test("a long summary is shortened to one line and a job without a summary falls back to its task", () => {
  const long = "word ".repeat(80);
  const a = jobNotices({ a: "running" }, [goal("a", "completed", { checkpoint: { summary: long } })], name).notices[0].text;
  assert.ok(a.length < 170 && a.endsWith("…"));
  assert.equal(jobNotices({ a: "running" }, [goal("a", "completed")], name).notices[0].text, "Kiran finished: Total the October sales");
});

test("a job that appears already finished (never seen working) is not announced", () => {
  assert.deepEqual(plain(jobNotices({}, [goal("new", "completed")], name).notices), []);
});

test("a job that stopped only for its work allowance says it waits for the Keep going tap", () => {
  const out = jobNotices({ a: "running" }, [goal("a", "paused", { detail: "Taking a break", needs_more: true })], name);
  assert.deepEqual(plain(out.notices.map(n => n.text)), ["Kiran's job is waiting for you to tap Keep going"]);
});

const { reportsDue, reportBackText, handedIn, taskWords } = load("jobNotices.ts");
const delegated = id => ({ tool: "team_delegate", text: `Handed a job to an employee\n\n{"task_id": "${id}", "employee": "Scout"}` });
const scoutName = id => ({ scout: "Scout", kiran: "Kiran" })[id] || "Smara";

test("the jobs a chat handed out are remembered with that chat, and old entries are dropped", () => {
  const handed = handedIn([delegated("g1"), { tool: "team_tasks", text: '"task_id": "g9"' }], "c1", { old: { thread: "c0", at: 1 } }, 1000_000);
  assert.deepEqual(plain(handed), { g1: { thread: "c1", at: 1000_000 } });
  assert.deepEqual(plain(handedIn([delegated("g1")], "c2", handed, 1000_100)), plain(handed));        // first chat keeps it
});

test("a finished job reports to the chat that handed it out, even after a switch or a restart, and only once", () => {
  const handed = { g1: { thread: "c1", at: 100 }, g2: { thread: "c2", at: 100 } };
  const goals = [goal("g1", "ready_for_review", { updated: 500, spec: { agent_id: "scout", objective: "gold rate" }, checkpoint: { summary: "Gold 7,210/g" } }),
    goal("g2", "completed", { updated: 500, spec: { agent_id: "kiran", objective: "sales" } })];
  const here = reportsDue(goals, handed, "c1", new Set(), [], scoutName);
  assert.deepEqual(plain(here.due.map(n => [n.goalId, n.tone, n.who])), [["g1", "done", "Scout"]]);   // g2 waits for its own chat
  assert.deepEqual(plain(reportsDue(goals, handed, "c2", new Set(), [], scoutName).due.map(n => n.goalId)), ["g2"]);
  assert.deepEqual(plain(reportsDue(goals, handed, "c1", new Set(["g1"]), [], scoutName).due), []);
  assert.equal(reportBackText(here.due[0]), "Scout is done (task g1). Read the report and give me the answer I asked for.");   // nativeView REPORT_BACK matches this exact text
});

test("a stuck job also reports back; a running one, a quiet watch or an old one does not", () => {
  const handed = { a: { thread: "c1", at: 100 }, b: { thread: "c1", at: 100 }, c: { thread: "c1", at: 100 }, d: { thread: "c1", at: 1000 } };
  const goals = [goal("a", "blocked", { updated: 500, spec: { agent_id: "scout" }, detail: "The portal wants a CAPTCHA" }), goal("b", "running", { updated: 500 }),
    goal("c", "completed", { updated: 500, checkpoint: { summary: "NOTHING_NEW" } }), goal("d", "completed", { updated: 200 })];
  const { due } = reportsDue(goals, handed, "c1", new Set(), [], scoutName);
  assert.deepEqual(plain(due.map(n => [n.goalId, n.tone])), [["a", "attention"]]);
  assert.equal(reportBackText(due[0]), "Scout is stuck (task a). Read the report and tell me what is needed to finish it.");
});

test("a report the manager already read in the chat counts as told", () => {
  const handed = { g1: { thread: "c1", at: 100 } };
  const goals = [goal("g1", "ready_for_review", { updated: 500 })];
  const read = [{ tool: "team_result", text: 'Read a task\'s report\n\n{"task_id": "g1", "state": "ready_for_review"}' }];
  assert.deepEqual(plain(reportsDue(goals, handed, "c1", new Set(), read, scoutName)), { due: [], read: ["g1"] });
  const stillRunning = [{ tool: "team_result", text: '{"task_id": "g1", "state": "running"}' }];
  assert.equal(reportsDue(goals, handed, "c1", new Set(), stillRunning, scoutName).due.length, 1);
});

test("a task from the phone is announced when it arrives and when it is done, in the owner's words", () => {
  const objective = "Draft the email to the supplier\n\nWhat the owner wrote on WhatsApp: \"mail them\"\n\n(Sent by the owner from their phone. Do it on this PC by yourself.)";
  const phone = (state, extra = {}) => goal("p1", state, { spec: { objective, from_phone: true }, ...extra });
  assert.equal(taskWords(phone("running")), 'Draft the email to the supplier\n\nWhat the owner wrote on WhatsApp: "mail them"');
  assert.deepEqual(plain(jobNotices(null, [phone("queued")], name).notices), []);                       // the first look is a baseline
  const arrived = jobNotices({}, [phone("queued")], name);
  assert.deepEqual(plain(arrived.notices.map(n => [n.tone, n.text])), [["phone", 'New task from your phone: Draft the email to the supplier What the owner wrote on WhatsApp: "mail them"']]);
  const done = jobNotices(arrived.states, [phone("ready_for_review", { checkpoint: { summary: "Draft saved, not sent" } })], name);
  assert.deepEqual(plain(done.notices.map(n => n.text)), ["Your phone task is done: Draft saved, not sent"]);
});

test("what waits for the owner is read from the jobs' states, with one tap each, and survives a restart", () => {
  const { needsYou } = load("jobNotices.ts");
  const now = 1_000_000;
  const jobs = [
    goal("ask", "awaiting_approval", { updated: now - 900_000, lease: "x" }),            // an asked OK never goes stale
    goal("more", "paused", { updated: now - 60, needs_more: true }),
    goal("just", "paused", { updated: now - 1, needs_more: true }),                        // about to be carried on by itself
    goal("mine", "paused", { updated: now - 60, detail: "Paused by user" }),               // the owner's own pause
    goal("dead", "blocked", { updated: now - 60, detail: "Cycle interrupted while waiting for the model turn (TimeoutError)." }),
    goal("said", "blocked", { updated: now - 60, detail: "Zepto shows a bot check; please clear it." }),
    goal("old", "blocked", { updated: now - 20 * 86_400, detail: "Old problem" }),
    goal("phone", "blocked", { updated: now - 60, spec: { from_phone: true } }),
    goal("done", "ready_for_review", { updated: now - 60 }),
  ];
  const found = plain(needsYou(jobs, now, new Set(), name));
  assert.deepEqual(found.map(item => [item.goalId, item.action, item.label]),
    [["ask", "open", "Answer"], ["more", "keep_going", "Keep going"], ["dead", "keep_going", "Try again"], ["said", "keep_going", "Try again"]]);
  assert.match(found[2].text, /it ran out of time/);
  assert.match(found[3].text, /Zepto shows a bot check/);
  assert.equal(needsYou(jobs, now, new Set(found.map(item => item.key)), name).length, 0);   // dismissed stays dismissed
});
