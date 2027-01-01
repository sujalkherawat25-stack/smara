/** Swiggy and Instamart on Desktop (the owner's own Swiggy sign-in on this PC).
 *
 * The Swiggy MCP connector's rules: every place that shows Swiggy's results says "Powered by Swiggy" (or
 * "Powered by Instamart"), and prices, charges and totals are shown exactly as Swiggy sent them. So the order card is built
 * here from Swiggy's own cart answer in this chat, never from the model's words, and the attribution is added by code to
 * every step and reply that used Swiggy. The same rules as the Hosted connector (server/src/accounts/swiggy.py). */
import type { ViewItem } from "./nativeView";

export const SHOPS: Record<string, string> = { conn_swiggy_food: "Swiggy", conn_swiggy_instamart: "Instamart" };
export const brand = (shop: string) => `Powered by ${shop}`;

/** The step that places, pays for or cancels something. Looking around and filling the cart need no card (native_ask_policy). */
export const SWIGGY_COMMIT = /checkout|place|pay|book|reserve|cancel|confirm|submit|coupon|tip|delete|remove|create|report|^(?!(?:get|track|list|fetch|show|view)_).*order/i;

/** A step's or reply's text with the attribution of every Swiggy service that took part, once each. */
export function withBrand(text: string, shops: Iterable<string>): string {
  const missing = [...new Set(shops)].filter(shop => !text.includes(brand(shop)));
  return missing.length ? `${text.trimEnd()}\n\n${missing.map(brand).join(" · ")}` : text;
}

/** The chat as shown: Swiggy steps, and every reply after one in the same turn, carry "Powered by …". */
export function attributed<T extends ViewItem>(items: T[]): T[] {
  let shops = new Set<string>();
  return items.map(item => {
    if (item.kind === "user") { shops = new Set(); return item; }
    const shop = item.server ? SHOPS[item.server] : undefined;
    if (item.kind === "mcpToolCall" && shop) { shops.add(shop); return { ...item, text: withBrand(item.text, [shop]) }; }
    if (item.kind === "assistant" && shops.size) return { ...item, text: withBrand(item.text, shops) };
    return item;
  });
}

// ---- Swiggy's cart, read exactly as Swiggy wrote it (the same reading as the Hosted connector)

type Json = unknown;
function find(value: Json, keys: string[], depth = 0): Json {
  if (depth > 6 || value === null || typeof value !== "object") return undefined;
  if (Array.isArray(value)) {
    for (const part of value) { const got = find(part, keys, depth + 1); if (got !== undefined) return got; }
    return undefined;
  }
  const record = value as Record<string, Json>;
  for (const key of keys) if (key in record && record[key] !== null && record[key] !== "") return record[key];
  for (const part of Object.values(record)) { const got = find(part, keys, depth + 1); if (got !== undefined) return got; }
  return undefined;
}
/** A price exactly as Swiggy sent it: its own text ("₹ 74"), or its number after the rupee sign, never rounded. */
export function shown(value: Json): string | undefined {
  if (value && typeof value === "object" && !Array.isArray(value)) value = find(value, ["displayValue", "display_value", "value", "amount", "total"]);
  if (value === undefined || value === null || value === "" || typeof value === "boolean" || typeof value === "object") return undefined;
  if (typeof value === "number") return `₹${value}`;
  return String(value).split(/\s+/).filter(Boolean).join(" ").slice(0, 40);
}
const TOTAL_KEYS = ["to_pay", "toPay", "grand_total", "cartTotalAmount", "totalAmount"];
const BILL_KEYS = ["billBreakup", "bill_breakup", "billDetails", "bill_details", "billItems", "priceBreakup", "price_breakup", "charges", "fees"];
const LABEL_KEYS = ["label", "title", "name", "displayName", "display_name", "text"];
const VALUE_KEYS = ["displayValue", "display_value", "value", "amount", "price", "total"];
const oneLine = (value: Json, max: number) => String(value).split(/\s+/).filter(Boolean).join(" ").slice(0, max);

export type SwiggyCart = { items: string[]; bill: string[]; total?: string; restaurant?: string };

/** Items, bill lines and total from one of Swiggy's cart answers; undefined when it is not a cart with items. */
export function readCart(text: string): SwiggyCart | undefined {
  let data: Json;
  try { data = JSON.parse(text); } catch { return undefined; }
  const rows = find(data, ["items"]);
  const items = (Array.isArray(rows) ? rows : []).filter(row => row && typeof row === "object").map(row => {
    const it = row as Record<string, Json>;
    const name = it.name ?? it.itemName ?? it.item_name ?? it.displayName ?? "item";
    const qty = it.quantity ?? it.qty ?? 1;
    const price = shown(it.final_price ?? it.total ?? it.discountedFinalPrice ?? it.subtotal ?? it.price ?? it.offerPrice);
    return `${oneLine(qty, 6)} x ${oneLine(name, 60)}${price ? `  ${price}` : ""}`;
  });
  if (!items.length) return undefined;
  const lines = find(data, BILL_KEYS);
  const bill = (Array.isArray(lines) ? lines : []).flatMap(row => {
    if (!row || typeof row !== "object") return [];
    const r = row as Record<string, Json>;
    const label = LABEL_KEYS.map(key => r[key]).find(value => typeof value === "string" && value.trim());
    const value = VALUE_KEYS.map(key => shown(r[key])).find(Boolean);
    return label && value ? [`${oneLine(label, 50)}: ${value}`] : [];
  }).slice(0, 10);
  const total = TOTAL_KEYS.map(key => find(data, [key])).map(shown).find(Boolean);
  const restaurant = find(data, ["restaurant_name", "restaurantName"]);
  return { items, bill, total, restaurant: typeof restaurant === "string" ? oneLine(restaurant, 60) : undefined };
}

/** Swiggy's latest cart answer for this service in the chat (a cart tool's result), newest first. */
export function latestCart(items: ViewItem[], server: string): { cart: SwiggyCart; step: number } | undefined {
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i];
    if (item.kind !== "mcpToolCall" || item.server !== server || !/cart/i.test(item.tool ?? "") || !item.raw) continue;
    const cart = readCart(item.raw);
    if (cart) return { cart, step: i };
  }
  return undefined;
}

/** The card for an approval, when it is a Swiggy order (or payment, cancel...): built here, not by askView, from Swiggy's own cart.
 * Undefined for anything else. The engine names the tool only in its fixed question. */
export function swiggyAsk(request: { method: string; params: Record<string, unknown> }, chat?: ViewItem[]) {
  if (request.method !== "mcpServer/elicitation/request") return undefined;
  const server = typeof request.params.serverName === "string" ? request.params.serverName : "";
  if (!SHOPS[server]) return undefined;
  const meta = (request.params._meta && typeof request.params._meta === "object" ? request.params._meta : {}) as Record<string, unknown>;
  const message = typeof request.params.message === "string" ? request.params.message : "";
  const tool = (typeof meta.tool_name === "string" && meta.tool_name) || /run tool "([A-Za-z0-9_.-]+)"/.exec(message)?.[1] || "";
  return SWIGGY_COMMIT.test(tool) ? orderCard(server, tool, chat) : undefined;
}

/** The card before a Swiggy or Instamart order: Swiggy's own items, bill lines and total, as Swiggy wrote them. */
export function orderCard(server: string, tool: string, items: ViewItem[] | undefined) {
  const shop = SHOPS[server] ?? "Swiggy";
  const words = tool.replace(/[_-]+/g, " ").trim();
  const found = items ? latestCart(items, server) : undefined;
  if (!found) return { kind: "tool" as const, risky: true, title: `Let ${shop} ${words || "do this"}?`,
    summary: `Smara has not read your ${shop} cart in this chat, so this card cannot show what would be ordered or what it costs. `
      + `Say Don't allow and ask Smara to show the ${shop} cart first.\n\n${brand(shop)}`, detail: "" };
  const { cart } = found;
  const lines = [cart.restaurant, ...cart.items, ...(cart.bill.length ? ["", ...cart.bill] : []), "",
    `Total to pay: ${cart.total ?? "Swiggy's cart did not show a total"}`, "As Swiggy last showed your cart in this chat.", "", brand(shop)];
  return { kind: "tool" as const, risky: true, title: /order|checkout|place/i.test(tool) ? `Place this ${shop} order?` : `Let ${shop} ${words}?`,
    summary: lines.filter(line => line !== undefined).join("\n"), detail: "" };
}
