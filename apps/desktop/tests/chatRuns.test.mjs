import test from "node:test";
import assert from "node:assert/strict";
import { applyRun, badgeFor, badgeText, opened, strongest, waitingChats, workingElsewhere } from "../src/chatRuns.ts";

const started = thread => ({ method: "turn/started", params: { threadId: thread, turn: { id: "t1" } } });
const ended = (thread, status = "completed") => ({ method: "turn/completed", params: { threadId: thread, turn: { id: "t1", status } } });

test("a turn starting marks that chat as working, and an end in another chat flags it as finished", () => {
  let runs = applyRun({}, started("A"), "A", 100);
  runs = applyRun(runs, started("B"), "A", 120);
  assert.deepEqual(Object.keys(runs).sort(), ["A", "B"]);
  assert.equal(badgeFor("B", runs, new Set()), "working");
  runs = applyRun(runs, ended("B"), "A", 200);        // the owner is in A, B finishes
  assert.equal(badgeFor("B", runs, new Set()), "done");
  assert.equal(badgeFor("A", runs, new Set()), "working");
});

test("a chat that ends while it is open is not flagged, and one that failed elsewhere says so", () => {
  let runs = applyRun({}, started("A"), "A", 1);
  runs = applyRun(runs, ended("A"), "A", 2);
  assert.equal(badgeFor("A", runs, new Set()), null);
  runs = applyRun(runs, started("B"), "A", 3);
  runs = applyRun(runs, ended("B", "failed"), "A", 4);
  assert.equal(badgeFor("B", runs, new Set()), "failed");
});

test("opening a chat clears its flag; a request outranks working", () => {
  let runs = applyRun({}, started("B"), "A", 1);
  runs = applyRun(runs, ended("B"), "A", 2);
  assert.equal(opened(runs, "B").B.done, false);
  assert.equal(opened(runs, "Z"), runs, "nothing to clear: same object");
  const waiting = waitingChats([{ params: { threadId: "B" } }, { params: {} }]);
  runs = applyRun(runs, started("B"), "A", 3);
  assert.equal(badgeFor("B", runs, waiting), "needs-you");
});

test("messages without a chat, and repeated messages, change nothing", () => {
  const runs = applyRun({}, started("A"), "A", 5);
  assert.equal(applyRun(runs, { method: "item/started", params: { threadId: "A" } }, "A", 6), runs);
  assert.equal(applyRun(runs, { method: "turn/started", params: {} }, "A", 6), runs);
  assert.equal(applyRun(runs, started("A"), "A", 5), runs, "same start again: same object, no re-render");
});

test("what a restart would cut off is every other working chat", () => {
  let runs = applyRun({}, started("A"), "A", 1);
  runs = applyRun(runs, started("B"), "A", 2);
  runs = applyRun(runs, started("C"), "A", 3);
  runs = applyRun(runs, ended("C"), "A", 4);
  assert.deepEqual(workingElsewhere(runs, "A"), ["B"]);
  assert.deepEqual(workingElsewhere(runs, "B"), ["A"]);
});

test("one employee shows the strongest of their chats, in plain words", () => {
  assert.equal(strongest(["done", "working"]), "working");
  assert.equal(strongest([null, "needs-you", "working"]), "needs-you");
  assert.equal(strongest([null]), null);
  assert.equal(badgeText("needs-you"), "Needs your OK");
  assert.equal(badgeText(null), "");
  for (const badge of ["needs-you", "working", "done", "failed"]) assert.doesNotMatch(badgeText(badge), /thread|turn|MCP|engine/i);
});
