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
const { deskTiles, deskAlerts, groupWaiting, channelLine, initial, stageTitle, planTitle, activityLine, dayLabel, todayIso, messageChoices, quoteDraft } = load("deskView.ts");
const plain = value => JSON.parse(JSON.stringify(value));

test("the top shows clients and fees always, and other numbers only when there is something", () => {
  const tiles = plain(deskTiles({ clients: 51, fees_overdue: 187875, filings_this_week: 35, documents_missing: 0, follow_ups_due: 1, leads: 0 }));
  assert.deepEqual(tiles.map(t => [t.value, t.label]), [["51", "clients"], ["₹1,87,875", "fees overdue"], ["35", "filings due this week"], ["1", "follow-up due"]]);
  assert.equal(tiles[1].tone, "warn");
  const empty = plain(deskTiles({}));
  assert.deepEqual(empty.map(t => t.value), ["0", "₹0"]);
  assert.equal(empty[1].tone, undefined);                                   // nothing owed is not a warning
  assert.equal(plain(deskTiles({ clients: 1 }))[0].label, "client");
});

test("what needs the owner's eye is said in one plain line each, and nothing when all is well", () => {
  assert.equal(deskAlerts({ clients: 3 }).length, 0);
  const lines = plain(deskAlerts({ filings_overdue: 1, conflicts: 2, unknown_sends: 1 }, "Dev")).map(a => a.text);
  assert.equal(lines[0], "1 filing is past the due date.");
  assert.match(lines[1], /^2 client details differ between your sheets\..*ask Dev to show you\.$/);
  assert.match(lines[2], /^1 message may not have gone .*will not send it again/);
  assert.match(plain(deskAlerts({ conflicts: 1 }))[0].text, /^1 client detail differs/);
});

test("waiting messages are grouped by kind in a fixed order, and unknown kinds go last", () => {
  const groups = plain(groupWaiting([
    { id: "1", why: "", kind: "docs_missing" }, { id: "2", why: "", kind: "fee_overdue" }, { id: "3", why: "", kind: "fee_overdue" },
    { id: "4", why: "", kind: "something_new" }, { id: "5", why: "" }, { id: "6", why: "", kind: "routine" },
  ]));
  assert.deepEqual(groups.map(g => [g.title, g.items.length]), [["Fee reminders", 2], ["Document requests", 1], ["From your routines", 1], ["Other messages", 2]]);
  assert.equal(groupWaiting([]).length, 0);
});

test("small words: the channel line and the round avatar's letter", () => {
  assert.equal(channelLine({ channel: "whatsapp", to: "98xx" }), "WhatsApp · 98xx");
  assert.equal(channelLine({ channel: "email" }), "Email");
  assert.equal(initial(" dev"), "D");
  assert.equal(initial(""), "S");
});

test("stages, plans, days and to-do lines read as plain words", () => {
  assert.equal(stageTitle("proposal"), "Quotation sent");
  assert.equal(stageTitle(""), "Client");
  assert.equal(planTitle("quote"), "Following up your quotation");
  assert.equal(activityLine("call", "Call about their enquiry"), "Call about their enquiry");      // never "Call · Call"
  assert.equal(activityLine("meeting", "Annual plan"), "Meeting · Annual plan");
  assert.equal(activityLine("stale", "Quiet for 12 days"), "Quiet for 12 days");
  assert.deepEqual(["2026-12-28", "2026-12-29", "2026-12-27", "2026-12-25", "2027-01-05", ""].map(d => dayLabel(d, "2026-12-28")),
    ["Today", "Tomorrow", "Yesterday", "3 days late", "5 Jan", ""]);
  assert.equal(todayIso(new Date(2027, 0, 5, 23, 30)), "2027-01-05");
});

test("only the messages that make sense for this person are offered, the likeliest first", () => {
  const person = extra => ({ kind: "lead", stage: "new", quotes: [], open_follow_ups: [], invoices: [], ...extra });
  const offered = client => plain(messageChoices(client, "2026-12-28")).map(c => c.template);
  assert.deepEqual(offered(person({})), ["lead_welcome"]);
  assert.deepEqual(offered(person({ stage: "contacted" })), ["lead_follow_up"]);
  assert.deepEqual(offered(person({ stage: "qualified", quotes: [{ number: "Q1", state: "draft" }] })), ["quote_send"]);
  assert.deepEqual(offered(person({ stage: "proposal", quotes: [{ number: "Q1", state: "sent" }] })), ["quote_follow_up"]);
  assert.deepEqual(offered(person({ stage: "lost" })), []);
  assert.deepEqual(offered(person({ kind: "client", stage: "won", open_follow_ups: [{ kind: "meeting", due: "2026-12-30" }],
    invoices: [{ amount: 100, paid: 0, due: "2026-12-01" }] })), ["meeting_invite", "fee_reminder", "welcome_client"]);
});

test("a quotation's total is shown before it is made, and a half-filled line is said plainly", () => {
  const row = (description, qty, rate, gst) => ({ description, qty, rate, gst });
  const good = plain(quoteDraft([row("Filing", "", "36,000", "18"), row("Books", "2", "12000", ""), row("", "", "", "18")]));
  assert.equal(good.total, 66480);
  assert.equal(good.items.length, 2);
  assert.equal(good.problem, "");
  assert.equal(quoteDraft([row("", "", "", "")]).problem, "Add at least one item.");
  assert.match(quoteDraft([row("Filing", "", "", "")]).problem, /name, a quantity and a rate/);
  assert.match(quoteDraft([row("Filing", "1", "100", "90")]).problem, /GST 0 to 40/);
});

test("messages a follow-up plan wants to send have their own plain names, new enquiries first", () => {
  const groups = plain(groupWaiting([
    { id: "1", why: "", kind: "client_welcome" }, { id: "2", why: "", kind: "fee_overdue" }, { id: "3", why: "", kind: "lead_new" },
    { id: "4", why: "", kind: "quote_follow" }, { id: "5", why: "", kind: "lead_step" },
  ]));
  assert.deepEqual(groups.map(g => g.title), ["New enquiries", "Quotation follow-ups", "Fee reminders", "Enquiry follow-ups", "Welcome messages"]);
});
