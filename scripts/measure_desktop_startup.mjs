#!/usr/bin/env node
// Measures how long the BUILT Smara Desktop takes from process start to a message box you can type in.
//
//   node scripts/measure_desktop_startup.mjs --exe "C:\path\to\smara-desktop.exe" [--runs 5] [--seed <folder>] [--label before]
//
// How it works (nothing here touches your real Smara data):
//   * every run gets a fresh temporary home: SMARA_DESKTOP_DATA_DIR, SMARA_DESKTOP_STATE and the WebView2 profile all
//     point into a temp folder. --seed copies the files of that folder into it first (a hand-made fixture; never
//     point it at the real %APPDATA%\Smara, it would copy sign-in tokens).
//   * the app's WebView2 is started with a local remote-debugging port, and this script reads the page through the
//     Chrome DevTools Protocol: when the page began loading, when the first paint happened, when the message box
//     existed, when a typed character really landed in it, and every backend call the page made (name, start, end).
//   * all times are milliseconds from the moment this script started the process.
//   * only the process this script started (and its children) is stopped at the end of each run.
//
// "Cold" start: a true cold start needs the OS file cache emptied (reboot, or RAMMap -E as administrator). This script
// cannot do that; run it right after a reboot with --runs 1 for the cold number. Later runs are warm.
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const args = process.argv.slice(2);
const option = (name, fallback) => { const i = args.indexOf(`--${name}`); return i >= 0 ? args[i + 1] : fallback; };
const exe = option("exe");
const runs = Number(option("runs", "3"));
const seed = option("seed", "");
const label = option("label", "run");
const port = Number(option("port", "9333"));
const limitMs = Number(option("limit", "40000"));
const settleMs = Number(option("settle", "4000"));
if (!exe || !fs.existsSync(exe)) { console.error("Give --exe <path to smara-desktop.exe>"); process.exit(2); }

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const wall = () => performance.timeOrigin + performance.now();

async function pageTarget() {
  try {
    const list = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
    return list.find(item => item.type === "page" && item.webSocketDebuggerUrl && !/^devtools:/.test(item.url));
  } catch { return null; }
}

class Cdp {
  constructor(url) { this.url = url; this.next = 1; this.waiting = new Map(); }
  open() {
    return new Promise((resolve, reject) => {
      this.socket = new WebSocket(this.url);
      this.socket.onopen = () => resolve();
      this.socket.onerror = () => reject(new Error("devtools connection failed"));
      this.socket.onmessage = event => {
        const message = JSON.parse(event.data);
        const done = this.waiting.get(message.id);
        if (done) { this.waiting.delete(message.id); done(message); }
      };
    });
  }
  send(method, params = {}) {
    const id = this.next++;
    return new Promise(resolve => { this.waiting.set(id, resolve); this.socket.send(JSON.stringify({ id, method, params })); });
  }
  async eval(expression) {
    const reply = await this.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    return reply.result?.result?.value;
  }
  close() { try { this.socket.close(); } catch { /* already closed */ } }
}

const PROBE = `(() => {
  const area = document.querySelector('textarea[aria-label="Message Smara"]');
  const paint = performance.getEntriesByName('first-contentful-paint')[0];
  const status = document.querySelector('[role=status]');
  return JSON.stringify({
    origin: performance.timeOrigin, now: performance.now(), fcp: paint ? paint.startTime : null,
    composer: !!area, enabled: !!area && !area.disabled, status: status ? status.textContent : null,
    value: area ? area.value : null, sendDisabled: (() => { const b = document.querySelector('button[aria-label="Send message"]'); return b ? b.disabled : null; })(),
    send: (() => { const b = document.querySelector('button[aria-label="Send message"]'); return b ? !b.disabled : null; })(),
    welcome: !!document.querySelector('.welcome, .hosted-welcome, [data-welcome]') });
})()`;

const NETWORK = `JSON.stringify(performance.getEntriesByType('resource')
  .filter(entry => /ipc\\.localhost|\\/ipc\\//.test(entry.name))
  .map(entry => ({ name: entry.name.split('/').pop(), start: performance.timeOrigin + entry.startTime, end: performance.timeOrigin + entry.responseEnd })))`;

function killTree(pid) { spawnSync("taskkill", ["/PID", String(pid), "/T", "/F"], { stdio: "ignore" }); }

async function once(index) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "smara-startup-"));
  if (seed) fs.cpSync(seed, home, { recursive: true });
  const profile = path.join(home, "webview");
  const env = {
    ...process.env,
    SMARA_DESKTOP_DATA_DIR: home,
    SMARA_DESKTOP_STATE: path.join(home, "desktop.json"),
    WEBVIEW2_USER_DATA_FOLDER: profile,
    WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: `--remote-debugging-port=${port} --remote-allow-origins=*`,
  };
  const t0 = wall();
  const child = spawn(exe, [], { env, stdio: "ignore", windowsHide: false });
  const result = { run: index + 1, label };
  let cdp = null, lastStatus, lastTrace;
  try {
    while (wall() - t0 < limitMs) {
      if (!cdp) {
        const target = await pageTarget();
        if (target) {
          cdp = new Cdp(target.webSocketDebuggerUrl);
          try { await cdp.open(); result.devtoolsMs = Math.round(wall() - t0); } catch { cdp = null; }
        }
      }
      if (cdp) {
        const raw = await cdp.eval(PROBE).catch(() => null);
        if (raw) {
          const probe = JSON.parse(raw);
          const at = ms => Math.round(ms - t0);
          if (process.argv.includes("--trace")) { const key = JSON.stringify([probe.composer, probe.value, probe.sendDisabled, probe.status]); if (key !== lastTrace) { lastTrace = key; console.log(`  [${Math.round(wall() - t0)} ms] box=${probe.composer} typed=${JSON.stringify(probe.value)} sendDisabled=${probe.sendDisabled} status=${JSON.stringify(probe.status)}`); } }
          result.pageStartMs ??= at(probe.origin);
          if (probe.fcp != null) result.firstPaintMs ??= at(probe.origin + probe.fcp);
          if (probe.composer) result.composerShownMs ??= Math.round(wall() - t0);
          if (probe.enabled && result.composerShownMs != null && result.typedMs == null) {
            await cdp.eval(`document.querySelector('textarea[aria-label="Message Smara"]').focus()`);
            await cdp.send("Input.insertText", { text: "a" });
            const typed = await cdp.eval(`document.querySelector('textarea[aria-label="Message Smara"]').value`);
            if (typed === "a") { result.typedMs = Math.round(wall() - t0); }
          }
          // The Send button appears once a character is typed and is enabled once the project and model are known.
          if (result.typedMs != null && probe.send === true && result.sendEnabledMs == null) result.sendEnabledMs = Math.round(wall() - t0);
          // The engine is up (status line empty = "Ready"): a message sent now goes out at once instead of waiting for the start.
          if (result.typedMs != null && probe.status === "" && result.engineReadyMs == null) result.engineReadyMs = Math.round(wall() - t0);
          if (result.sendEnabledMs != null && result.engineReadyMs != null) { result.status = probe.status; break; }
          if (probe.status !== lastStatus) { lastStatus = probe.status; (result.statusChanges ??= []).push([Math.round(wall() - t0), probe.status]); }
        }
      }
      await sleep(25);
    }
    if (result.sendEnabledMs == null || result.engineReadyMs == null) result.problem = "the app did not reach Send enabled and engine ready within the limit";
    if (cdp) {
      await sleep(settleMs);   // let the page finish its background calls so they show in the list
      const calls = JSON.parse((await cdp.eval(NETWORK).catch(() => "[]")) || "[]");
      result.calls = calls.map(call => ({ name: call.name, startMs: Math.round(call.start - t0), endMs: Math.round(call.end - t0) }))
        .sort((a, b) => a.startMs - b.startMs);
    }
  } finally {
    if (cdp) cdp.close();
    killTree(child.pid);
    await sleep(800);
    try { fs.rmSync(home, { recursive: true, force: true }); } catch { /* a helper may still hold a file */ }
  }
  return result;
}

const all = [];
for (let i = 0; i < runs; i++) {
  const result = await once(i);
  all.push(result);
  const { calls, ...line } = result;
  console.log(JSON.stringify(line));
  if (calls && process.argv.includes("--calls")) for (const call of calls) console.log(`    ${String(call.startMs).padStart(6)} -> ${String(call.endMs).padStart(6)} ms  ${call.name}`);
  await sleep(1500);
}
for (const [field, words] of [["typedMs", "a typed character lands in the message box"], ["sendEnabledMs", "Send is enabled (a message can be sent; it waits for the engine if needed)"], ["engineReadyMs", "the engine is connected (status Ready: a message goes out with no wait)"]]) {
  const values = all.map(r => r[field]).filter(v => typeof v === "number").sort((a, b) => a - b);
  if (values.length) console.log(`${label}: ${words}: median ${values[Math.floor(values.length / 2)]} ms, min ${values[0]}, max ${values[values.length - 1]} over ${values.length} run(s)`);
}
