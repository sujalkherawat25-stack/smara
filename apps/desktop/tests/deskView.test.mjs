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
const { deskTiles, deskAlerts, groupWaiting, channelLine, initial } = load("deskView.ts");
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
