/** Connectors the owner plugged in (Settings > Connectors): view helpers and the ask card for their tools. */

export type Connector = { id: string; label: string; kind: "http" | "stdio"; url: string; command: string; args: string[]; enabled: boolean; has_token: boolean; sign_in?: boolean; env_names: string[] };
export type ConnectorList = { connectors: Connector[]; limit: number; odoo?: OdooInfo };
/** The owner's Odoo as the PC tells it (native_odoo.listing): never the key. */
export type OdooInfo = { connected: boolean; url?: string; database?: string; company?: string; gstin?: string; since?: string; key_until?: string;
  key_days_left?: number; warning?: string; apps?: Record<string, boolean> };

/** Why the Odoo Connect button is off, or "" when the form is complete. The PC checks again, and tries the key once. */
export function odooProblem(form: { url: string; database: string; key: string; keyUntil: string }): string {
  const url = form.url.trim();
  if (!/^https:\/\/[^\s/]+\/?$/i.test(url) && !/^http:\/\/(127\.0\.0\.1|localhost|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+)(:\d+)?\/?$/i.test(url))
    return "Paste your Odoo's address, like https://yourcompany.odoo.com (nothing after the name).";
  if (!/^[A-Za-z0-9_.-]{0,63}$/.test(form.database.trim())) return "The database name has letters, digits, dots, dashes or underscores only.";
  if (!/^[A-Za-z0-9_-]{16,128}$/.test(form.key.trim())) return "Paste the API key from Odoo: Preferences > Account Security > New API Key.";
  if (form.keyUntil && !/^\d{4}-\d{2}-\d{2}$/.test(form.keyUntil)) return "Give the key's end date, or leave it empty.";
  return "";
}

/** One line about the connected Odoo for the list. */
export function odooLine(info: OdooInfo): string {
  if (!info.connected) return "";
  let host = info.url ?? "";
  try { host = new URL(host).host; } catch { /* keep as given */ }
  const until = typeof info.key_days_left === "number" ? (info.key_days_left < 0 ? " · API key has run out" : ` · API key good for ${info.key_days_left} more day(s)`) : "";
  return `${info.company || "Odoo"} · ${host}${info.database ? ` · ${info.database}` : ""}${until}`;
}

/** What a connector's address or command looks like in the list. */
export function connectorTarget(item: Connector): string {
  if (item.kind === "http") { try { return new URL(item.url).host; } catch { return item.url; } }
  return [item.command, ...item.args].join(" ").slice(0, 80);
}

/** Why the Add button is off, or "" when the form is complete. */
export function connectorProblem(form: { label: string; kind: "http" | "stdio"; url: string; command: string }): string {
  if (!form.label.trim()) return "Give it a name, like Gmail.";
  if (form.kind === "http") return /^https:\/\/[^\s/]+/i.test(form.url.trim()) || /^http:\/\/(127\.0\.0\.1|localhost)[:/]/i.test(form.url.trim()) ? "" : "Paste the service's https address.";
  return form.command.trim() ? "" : "Enter the command that starts it, like npx.";
}

/** Splits an arguments line into a list, keeping quoted parts together. */
export function splitArgs(line: string): string[] {
  const out: string[] = [];
  for (const match of line.matchAll(/"([^"]*)"|'([^']*)'|(\S+)/g)) out.push(match[1] ?? match[2] ?? match[3]);
  return out;
}
