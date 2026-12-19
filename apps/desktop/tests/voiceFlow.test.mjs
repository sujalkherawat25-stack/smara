import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";

const module = { exports: {} };
const code = ts.transpileModule(readFileSync(new URL("../src/voiceFlow.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
vm.runInNewContext(code, { module, exports: module.exports });
const { VOICE_LIMIT_S, formatClock, loadVoiceAuto, saveVoiceAuto, afterStop, voiceHint, loadVoiceMode, saveVoiceMode, speechLanguage, spokenSummary, lastReply, SPOKEN_LIMIT } = module.exports;
const memory = () => { const data = new Map(); return { getItem: k => data.get(k) ?? null, setItem: (k, v) => data.set(k, v), removeItem: k => data.delete(k), data }; };

test("the recording clock reads like 0:07 and never goes negative or breaks on junk", () => {
  assert.equal(formatClock(0), "0:00");
  assert.equal(formatClock(7), "0:07");
  assert.equal(formatClock(25), "0:25");
  assert.equal(formatClock(65.9), "1:05");
  assert.equal(formatClock(-3), "0:00");
  assert.equal(formatClock(Number.NaN), "0:00");
});

test("the recording line shows the clock against the 25 second limit; other states show nothing extra", () => {
  assert.equal(VOICE_LIMIT_S, 25);
  assert.equal(voiceHint("recording", 7), "Listening · 0:07 / 0:25");
  assert.equal(voiceHint("working", 0), "Turning your voice into text…");
  assert.equal(voiceHint("idle", 3), "");
  assert.equal(voiceHint("ask", 3), "");
});

test("a recording is sent for text only after the owner has agreed, or after they chose not to be asked again", () => {
  assert.equal(afterStop(false, false), "ask", "the first time it asks");
  assert.equal(afterStop(true, false), "transcribe");
  assert.equal(afterStop(true, true), "too-large", "a clip over the size limit is never sent, even with the saved choice");
  assert.equal(afterStop(false, true), "too-large");
});

test("the 'don't ask again' choice is remembered, can be turned back off, and blocked storage keeps asking", () => {
  const storage = memory();
  assert.equal(loadVoiceAuto(storage), false);
  saveVoiceAuto(storage, true);
  assert.equal(loadVoiceAuto(storage), true);
  saveVoiceAuto(storage, false);
  assert.equal(loadVoiceAuto(storage), false);
  assert.equal(loadVoiceAuto(undefined), false);
  const broken = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); }, removeItem() { throw new Error("blocked"); } };
  assert.equal(loadVoiceAuto(broken), false);
  assert.doesNotThrow(() => saveVoiceAuto(broken, true));
  storage.setItem("smara.voiceAutoTranscribe", "yes");
  assert.equal(loadVoiceAuto(storage), false, "only an exact saved choice counts");
});

test("voice mode is off until turned on, and is remembered", () => {
  const store = memory();
  assert.equal(loadVoiceMode(store), false);
  saveVoiceMode(store, true); assert.equal(loadVoiceMode(store), true);
  saveVoiceMode(store, false); assert.equal(loadVoiceMode(store), false);
  assert.equal(loadVoiceMode({ getItem() { throw new Error("blocked"); } }), false);
});

test("the spoken answer is the start of the reply, without code, links or Markdown marks", () => {
  const reply = "**Done!** I saved the file.\n\n```js\nconsole.log(1)\n```\n- See [the report](https://x.example/r) for more.\n# Next\nAnything else?";
  const said = spokenSummary(reply);
  assert.equal(said, "Done! I saved the file. See the report for more. Next Anything else?");
  const long = "This is one sentence that goes on. ".repeat(30);
  const cut = spokenSummary(long);
  assert(cut.length <= SPOKEN_LIMIT && cut.endsWith("."));
  assert.equal(spokenSummary(""), "");
});

test("the Hindi voice is used only when the reply is mostly Devanagari", () => {
  assert.equal(speechLanguage("आपका काम हो गया"), "hi-IN");
  assert.equal(speechLanguage("Ho gaya, file bhej di"), "en-IN");
  assert.equal(speechLanguage("12345"), "en-IN");
});

test("the reply to speak is the newest one after the person's last message", () => {
  assert.equal(lastReply([{ kind: "user", text: "hi" }]), "");
  assert.equal(lastReply([{ kind: "user", text: "hi" }, { kind: "commandExecution" }, { kind: "assistant", text: "Hello" }]), "Hello");
  assert.equal(lastReply([{ kind: "assistant", text: "Old" }, { kind: "user", text: "again" }, { kind: "commandExecution" }]), "");
});
