import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";
const module = { exports: {} };
const code = ts.transpileModule(readFileSync(new URL("../src/automations.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
vm.runInNewContext(code, { module, exports: module.exports, Date });
const a = module.exports;
const NOW = 1_800_000_000;
const trigger = (extra = {}) => ({ id: "t1", name: "Bills", employee: "isha", employee_name: "Isha", kind: "folder", when: "a new PDF file lands in D:\\Bills",
  task: "Enter each bill as a draft in Odoo", skill: "", state: "active", per_day: 20, fires: 0, last_fired: null, last_check: NOW - 30,
  error: "", waiting: "", last_job: "", last_job_state: "", recent: [], ...extra });

test("a trigger reads as one sentence and one status line", () => {
  assert.equal(a.triggerSentence(trigger()), "When a new PDF file lands in D:\\Bills, Isha: enter each bill as a draft in Odoo");
  assert.deepEqual({ ...a.triggerStatus(trigger(), NOW) }, { text: "Watching · nothing new yet · looked just now", tone: "ok" });
  assert.equal(a.triggerStatus(trigger({ fires: 3, last_fired: NOW - 7200 }), NOW).text, "Watching · 3 jobs so far · last 2 h ago");
  assert.equal(a.triggerStatus(trigger({ error: "Daily limit reached: new items wait for tomorrow" }), NOW).tone, "warn");
  assert.equal(a.triggerStatus(trigger({ waiting: "its last job is still working" }), NOW).text, "New items wait: its last job is still working");
  assert.equal(a.triggerStatus(trigger({ state: "paused", error: "x" }), NOW).tone, "muted");
  assert.equal(a.triggerStatus(trigger({ fires: 1, last_fired: NOW - 60, last_job_state: "blocked" }), NOW).text,
    "Watching · 1 job so far · the last one needs you in Isha's chat");
});

test("a running job says what it is doing and how long since it last moved", () => {
  const goal = { state: "running", detail: "Reading inv-203.pdf", updated: NOW - 20, events: [
    { kind: "activity", body: { summary: "Opening gst.gov.in" } }, { kind: "activity", body: { summary: "Thinking about the next step" } },
    { kind: "activity", body: { summary: "Saving GSTR-1.csv" } }, { kind: "activity", body: { summary: "Reading inv-203.pdf" } }] };
  assert.deepEqual(JSON.parse(JSON.stringify(a.liveLine(goal, NOW))), { now: "Reading inv-203.pdf", tone: "working", since: "just now", earlier: ["Saving GSTR-1.csv", "Opening gst.gov.in"] });
  assert.equal(a.liveLine({ ...goal, updated: NOW - 600 }, NOW).tone, "quiet");
});

test("a job stopped by a card says so in the card's words", () => {
  const line = a.liveLine({ state: "awaiting_approval", detail: "Sending" }, NOW, "\nSend “Invoice 12” to Sharma Traders?\nDetails…");
  assert.equal(line.now, "Stopped for your OK: Send “Invoice 12” to Sharma Traders?");
  assert.equal(line.tone, "waiting");
});

test("elapsed and ago read plainly", () => {
  assert.equal(a.elapsed(NOW - 125, NOW), "2 min 05 s");
  assert.equal(a.elapsed(NOW - 4000, NOW), "1 h 6 min");
  assert.equal(a.ago(null, NOW), "never");
  assert.equal(a.ago(NOW - 90000, NOW), "yesterday");
});

test("the page names a folder by its last part, a file by its name, and counts in words", () => {
  const item = trigger({ when: "a new PDF file lands in D:\\Office\\Bills (or a folder inside it)", source: { folder: "D:\\Office\\Bills", subfolders: true } });
  assert.equal(a.triggerWhen(item), "a new PDF file lands in “Bills” (or a folder inside it)");
  assert.equal(a.triggerWhen(trigger({ kind: "email", when: "a new email arrives from gst.gov.in" })), "a new email arrives from gst.gov.in");
  assert.equal(a.triggerTask(trigger({ task: "Read  each\nbill" })), "Isha: Read each bill");
  assert.equal(a.arrivalName("File D:\\Office\\Bills\\inv-203.pdf (2 KB)"), "inv-203.pdf (2 KB)");
  assert.equal(a.arrivalName("Email from gst.gov.in: Notice"), "Email from gst.gov.in: Notice");
  assert.equal(a.counted(1, "job", "jobs"), "1 job");
  assert.equal(a.counted(3, "time", "times"), "3 times");
});

test("a kind of file is picked as a group: Excel is xlsx, xls and xlsm together", () => {
  const excel = a.FILE_GROUPS.find(group => group.label === "Excel").types;
  assert.deepEqual([...a.toggleGroup(["pdf"], excel)], ["pdf", "xlsx", "xls", "xlsm"]);
  assert.deepEqual([...a.toggleGroup(["pdf", "xlsx", "xls", "xlsm"], excel)], ["pdf"]);
  assert.deepEqual([...a.toggleGroup(["pdf", "xls"], excel)], ["pdf", "xls", "xlsx", "xlsm"]);        // part picked: the rest is added
  assert.deepEqual([...a.FILE_GROUPS.flatMap(group => group.types)].sort(),
    ["csv", "doc", "docx", "jpeg", "jpg", "json", "pdf", "png", "txt", "xls", "xlsm", "xlsx", "xml", "zip"]);   // every kind the PC accepts
});
