import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";
const module = { exports: {} };
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../src/swiggy.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { module, exports: module.exports });
const { attributed, readCart, swiggyAsk, withBrand } = module.exports;

const CART = JSON.stringify({ data: { restaurant_name: "Sample Kitchen", items: [
  { name: "Paneer Roll", quantity: 2, final_price: "₹ 238" }, { itemName: "Lassi", qty: 1, price: 60 }],
  billBreakup: [{ label: "Item total", displayValue: "₹298" }, { label: "Delivery fee", value: 25 }, { label: "", value: 3 }],
  to_pay: "₹ 323.50" } });
const step = (over = {}) => ({ id: "t1", kind: "mcpToolCall", text: "Get food cart", server: "conn_swiggy_food", tool: "get_food_cart", raw: CART, status: "completed", ...over });
const ask = (tool, server = "conn_swiggy_food") => ({ method: "mcpServer/elicitation/request",
  params: { serverName: server, message: `Allow the ${server} MCP server to run tool "${tool}"?`, _meta: { tool_name: tool } } });

test("a cart is read exactly as Swiggy wrote it: its own price text, numbers only get the rupee sign", () => {
  const cart = readCart(CART);
  assert.deepEqual([...cart.items], ["2 x Paneer Roll  ₹ 238", "1 x Lassi  ₹60"]);
  assert.deepEqual([...cart.bill], ["Item total: ₹298", "Delivery fee: ₹25"]);
  assert.equal(cart.total, "₹ 323.50");
  assert.equal(cart.restaurant, "Sample Kitchen");
  assert.equal(readCart("not json"), undefined);
  assert.equal(readCart(JSON.stringify({ items: [] })), undefined);
});

test("the order card shows Swiggy's own cart and total, marked risky, with the brand", () => {
  const view = swiggyAsk(ask("place_food_order"), [step()]);
  assert.equal(view.title, "Place this Swiggy order?");
  assert.equal(view.risky, true);
  assert.match(view.summary, /2 x Paneer Roll {2}₹ 238/);
  assert.match(view.summary, /Total to pay: ₹ 323\.50/);
  assert.match(view.summary, /Powered by Swiggy$/);
});

test("without a cart read in this chat the card says so instead of guessing a price", () => {
  const view = swiggyAsk(ask("checkout", "conn_swiggy_instamart"), [step()]);      // a Food cart is not an Instamart cart
  assert.match(view.summary, /has not read your Instamart cart/);
  assert.match(view.summary, /Powered by Instamart$/);
  assert.equal(view.risky, true);
});

test("looking and cart steps, and other connectors, keep the ordinary card", () => {
  assert.equal(swiggyAsk(ask("search_restaurants"), [step()]), undefined);
  assert.equal(swiggyAsk(ask("update_food_cart"), [step()]), undefined);
  assert.equal(swiggyAsk(ask("get_food_orders"), [step()]), undefined);
  assert.equal(swiggyAsk(ask("send_mail", "conn_gmail"), [step()]), undefined);
});

test("Swiggy steps and the replies after them in the same turn say Powered by, once; a new message starts clean", () => {
  const shown = attributed([
    { id: "u1", kind: "user", text: "order rolls" }, step(), step({ id: "t2", server: "conn_swiggy_instamart", tool: "get_cart" }),
    { id: "a1", kind: "assistant", text: "Your cart is ready." }, { id: "u2", kind: "user", text: "thanks" },
    { id: "a2", kind: "assistant", text: "You're welcome." }]);
  assert.match(shown[1].text, /Powered by Swiggy$/);
  assert.match(shown[2].text, /Powered by Instamart$/);
  assert.equal(shown[3].text, "Your cart is ready.\n\nPowered by Swiggy · Powered by Instamart");
  assert.equal(shown[5].text, "You're welcome.");
  assert.equal(withBrand("Done.\n\nPowered by Swiggy", ["Swiggy"]), "Done.\n\nPowered by Swiggy");
});
