import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";
const module = { exports: {} };
const code = ts.transpileModule(readFileSync(new URL("../src/signIn.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
vm.runInNewContext(code, { module, exports: module.exports });
const s = module.exports;

test("the waiting line tells the owner the one next thing", () => {
  assert.match(s.waitingText("pending"), /just press Send/);
  assert.match(s.waitingText(undefined), /WhatsApp or Telegram/);
  assert.match(s.waitingText("asked"), /Tap Yes/);
  assert.match(s.waitingText("denied"), /nothing was connected/);
  assert.match(s.waitingText("expired"), /new code/);
});

test("the card shows the whole message to send, and where, from the server's own links", () => {
  const at = s.chatAddresses({ whatsapp: "https://wa.me/919800000001?text=login%20ABCD-EFGH", telegram: "https://t.me/demo_bot?start=login_ABCD-EFGH" });
  assert.equal(at.whatsapp, "+91 98000 00001");
  assert.equal(at.telegram, "@demo_bot");
  const none = s.chatAddresses({ whatsapp: "https://evil.example/wa.me/919800000001" });
  assert.equal(none.whatsapp + none.telegram, "");
  const source = readFileSync(new URL("../src/ui/SignInCard.tsx", import.meta.url), "utf8");
  assert.match(source, /aria-label="The message to send">\{state\.message\}/);
});

test("minutes left never goes below zero and rounds up", () => {
  assert.equal(s.minutesLeft(1000 + 61, 1000), 2);
  assert.equal(s.minutesLeft(1000 + 600, 1000), 10);
  assert.equal(s.minutesLeft(900, 1000), 0);
});

test("only approved, denied and expired end a sign-in", () => {
  for (const x of ["approved", "denied", "expired"]) assert.equal(s.finished(x), true);
  for (const x of ["pending", "asked", "none", undefined]) assert.equal(s.finished(x), false);
});

test("the connected line follows the helper chip", () => {
  assert.equal(s.connectedLine("Demo Shop", "Hosted: connected to Demo Shop"), "Connected to Demo Shop");
  assert.equal(s.connectedLine("Demo Shop", "Hosted: offline"), "Signed in to Demo Shop · reconnecting");
  assert.equal(s.connectedLine("", "Hosted: paused"), "Signed in to your shop · paused");
});

test("the sign-in check keeps running while the window redraws (it must not restart on a new onChange)", () => {
  const source = readFileSync(new URL("../src/ui/SignInCard.tsx", import.meta.url), "utf8");
  assert.match(source, /changed\.current = onChange/);
  assert.match(source, /\}, POLL_MS\);\s*return \(\) => window\.clearInterval\(timer\);\s*\}, \[state\.waiting\]\);/);
});

test("someone who skipped sign-in can still sign in from Settings > Models, where every hint points", () => {
  const settings = readFileSync(new URL("../src/NativeSettings.tsx", import.meta.url), "utf8");
  assert.match(settings, /: <SignInCard helperLabel="" locked=\{disabled\} onChange=\{event => onSignedIn\?\.\(event\)\} \/>\}/);
  const app = readFileSync(new URL("../src/NativeApp.tsx", import.meta.url), "utf8");
  assert.match(app, /<NativeSettings [^\n]*onSignedIn=\{event => void afterSignIn\(event\)\} signedOut=\{signedIn === false\}/);
  const empty = readFileSync(new URL("../src/ui/EmptyChat.tsx", import.meta.url), "utf8");
  assert.match(empty, /Sign in to Smara, or add your own AI service, in Settings > Models to get started\./);
});

test("a PC the server signed out is not shown as ready, and a new sign-in restarts the engine that holds the old token", () => {
  const settings = readFileSync(new URL("../src/NativeSettings.tsx", import.meta.url), "utf8");
  assert.match(settings, /\{smaraModel && !signedOut\n/);
  const card = readFileSync(new URL("../src/ui/SignInCard.tsx", import.meta.url), "utf8");
  assert.match(card, /next\.state === "approved"\) \{ await bridgeEnsure\(\)\.catch\(\(\) => undefined\); changed\.current\("approved"\); \}/);
  const app = readFileSync(new URL("../src/NativeApp.tsx", import.meta.url), "utf8");
  assert.match(app, /if \(event === "approved"\) setRestartForSignIn\(true\);/);
  assert.match(app, /if \(!connected \|\| !active \|\| !isSmaraModel\(active\)\) \{ setRestartForSignIn\(false\); return; \}/);
  assert.match(app, /if \(await disconnect\(true, "Restarting Smara…"\)\) await connect\(\);/);
  assert.match(app, /<HostedPanel [^\n]*void afterSignIn\(event\);/);
  assert.match(app, /else if \(kind === "signin"\) \{ void refreshSignIn\(\); setSettingsOpen\(false\); setPanel\("hosted"\); \}/);
});
