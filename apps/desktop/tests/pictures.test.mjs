import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";

const load = name => {
  const module = { exports: {} };
  const code = ts.transpileModule(readFileSync(new URL(`../src/${name}.ts`, import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  vm.runInNewContext(code, { module, exports: module.exports });
  return module.exports;
};
const pictures = load("pictures"), view = load("nativeView"), context = load("nativeContext");
const plain = value => JSON.parse(JSON.stringify(value));
const clipboard = (text, ...types) => ({ getData: () => text, files: types.map(type => ({ type })) });

test("a screenshot on the clipboard is pasted as a picture; copied text stays text", () => {
  assert.equal(pictures.pastedPictures(clipboard("", "image/png")).length, 1);
  assert.equal(pictures.pastedPictures(clipboard("A1\tB1", "image/png")).length, 0, "Excel puts a snapshot beside copied cells");
  assert.equal(pictures.pastedPictures(clipboard("", "application/pdf")).length, 0);
  assert.equal(pictures.pastedPictures(null).length, 0);
});

test("a large picture is made small enough to send, keeping its shape", () => {
  assert.deepEqual(plain(pictures.fitWithin(4000, 3000)), { width: 1600, height: 1200 });
  assert.deepEqual(plain(pictures.fitWithin(800, 600)), { width: 800, height: 600 });
});

test("pictures are handed over as files on this PC", () => {
  assert.equal(pictures.joinPath(String.raw`C:\Shop` + "\\", "Smara pictures/picture-1.png"), String.raw`C:\Shop\Smara pictures\picture-1.png`);
  assert.equal(pictures.joinPath("/home/owner/shop/", "Smara pictures/picture-1.png"), "/home/owner/shop/Smara pictures/picture-1.png");
  assert.deepEqual(plain(pictures.pictureInput(String.raw`C:\a.png`)), { type: "localImage", path: String.raw`C:\a.png` });
  assert.equal(pictures.isPicturePath("Bills/Photo.JPG"), true);
  assert.equal(pictures.isPicturePath("Tally_export.xlsx"), false);
});

test("only Gemma 4 among Sarvam's own models reads pictures", () => {
  assert.equal(pictures.modelReadsPictures({ model: "glm5.3", base_url: "https://api.sarvam.ai/v2" }), false);
  assert.equal(pictures.modelReadsPictures({ model: "gemma4", base_url: "https://api.sarvam.ai/v1" }), true);
  assert.equal(pictures.modelReadsPictures({ model: "smara", base_url: "https://smara.example.test/bridge/llm/v1" }), true);
});

test("a sent picture is shown in the owner's message, not written as a word", () => {
  const shown = plain(view.displayItem({ id: "u", type: "userMessage", content: [
    { type: "text", text: "What is the total?" }, { type: "localImage", path: "C:/p/bill.png" }, { type: "image", url: "data:image/png;base64,AA" }] }));
  assert.equal(shown.text, "What is the total?");
  assert.deepEqual(shown.pictures, [{ path: "C:/p/bill.png" }, { url: "data:image/png;base64,AA" }]);
  const remote = plain(view.displayItem({ id: "r", type: "userMessage", content: [{ type: "image", url: "https://example.test/x.png" }] }));
  assert.equal(remote.text, "[image]", "a picture on the web is never fetched just to show a message");
  assert.equal(remote.pictures, undefined);
});

test("a picture picked from the project is marked as already attached", () => {
  const files = [{ name: "bill.png", path: "Bills/bill.png", directory: false, size: 1 }, { name: "a.txt", path: "a.txt", directory: false, size: 1 }];
  const message = context.contextMessage("Check these", files, new Set(["Bills/bill.png"]));
  assert.match(message, /"path": "Bills\/bill.png",\s+"attached_as_picture": true/);
  assert.match(message, /look at them directly/);
  assert.doesNotMatch(context.contextMessage("Check", files), /attached_as_picture/);
});
