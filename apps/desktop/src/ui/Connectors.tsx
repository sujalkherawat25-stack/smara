import { useCallback, useEffect, useRef, useState } from "react";
import { connectorProblem, connectorTarget, odooLine, odooProblem, splitArgs, type Connector, type ConnectorList, type OdooInfo } from "../connectors";

const BLANK = { label: "", kind: "http" as "http" | "stdio", url: "", command: "", args: "", token: "", envName: "", envValue: "" };
const ODOO_BLANK = { url: "", database: "", key: "", keyUntil: "" };

/** Services the owner plugs in. Each one is an extra set of tools; a call asks in the chat unless the owner chose Full auto. */
export default function Connectors({ locked, send }: { locked: boolean; send: (operation: string, values: Record<string, unknown>) => Promise<unknown> }) {
  // Sent through the settings call, so a change the running engine cannot pick up restarts it first.
  const latest = useRef(send); latest.current = send;
  const call = useCallback(async (action: string, values: Record<string, unknown> = {}) => await latest.current("connectors", { action, ...values }) as ConnectorList, []);
  const [list, setList] = useState<Connector[]>([]);
  const [loaded, setLoaded] = useState(false);       // until the first read, say nothing rather than "Nothing connected yet"
  const [form, setForm] = useState(BLANK);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [odoo, setOdoo] = useState<OdooInfo>({ connected: false });
  const [odooForm, setOdooForm] = useState(ODOO_BLANK);
  const [addingOdoo, setAddingOdoo] = useState(false);
  const take = (result: ConnectorList) => { setList(result.connectors); setOdoo(result.odoo ?? { connected: false }); return result; };
  const refresh = useCallback(async () => { try { const result = await call("list"); setList(result.connectors); setOdoo(result.odoo ?? { connected: false }); } catch (reason) { setError(String(reason)); } finally { setLoaded(true); } }, [call]);
  useEffect(() => { void refresh(); }, [refresh]);
  const run = async (work: () => Promise<ConnectorList>, done: string) => {
    setBusy(true); setError(""); setNotice("");
    try { take(await work()); setNotice(done); } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  };
  const problem = connectorProblem(form);
  const runNotice = async (action: string, values: Record<string, unknown>) => {
    setBusy(true); setError(""); setNotice("");
    try { const result = await call(action, values) as ConnectorList & { notice?: string }; take(result); setNotice(result.notice ?? "Done."); }
    catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  };
  const hasSwiggy = list.some(item => item.id.startsWith("swiggy_"));
  const hasZepto = list.some(item => item.id === "zepto");
  const odooIssue = odooProblem(odooForm);
  const connectOdoo = async () => {
    await runNotice("odoo_connect", { url: odooForm.url.trim(), database: odooForm.database.trim(), key: odooForm.key.trim(), key_until: odooForm.keyUntil });
    setOdooForm(ODOO_BLANK); setAddingOdoo(false);
  };
  const submit = () => run(async () => {
    const env = form.kind === "stdio" && form.envName.trim() ? { [form.envName.trim()]: form.envValue } : {};
    const result = await call("save", { label: form.label, kind: form.kind, url: form.url, command: form.command, args: splitArgs(form.args), env, token: form.token });
    setForm(BLANK); setAdding(false);
    return result;
  }, "Connected. It works from your next message; Smara asks before each use, unless you chose Full auto.");

  return <section className="settings-card connectors" aria-label="Connectors">
    <h2>Connectors</h2>
    <p>Plug in a service that offers an MCP server (Gmail, Google Sheets, Notion, Slack and more) and your agents can use it as a tool. Smara asks you in the chat before each use (unless you chose Full auto), and only you can add or remove one here.</p>
    {error && <p role="alert" className="native-error">{error}</p>}
    {notice && <p role="status" className="settings-notice">{notice}</p>}
    {!loaded && <p className="inbox-empty">Loading…</p>}
    {loaded && list.length === 0 && !odoo.connected && !adding && <p className="inbox-empty">Nothing connected yet.</p>}
    {odoo.connected && <ul className="connector-list"><li className="connector-row" data-off="false">
      <div><strong>Odoo</strong><small>{odooLine(odoo)}</small>{odoo.warning && <small className="native-error">{odoo.warning}</small>}</div>
      <div className="connector-actions">
        <button disabled={locked || busy} onClick={() => { setOdooForm({ ...ODOO_BLANK, url: odoo.url ?? "", database: odoo.database ?? "" }); setAddingOdoo(true); }}>New key</button>
        <button className="danger-action" disabled={locked || busy} onClick={() => { if (window.confirm("Remove Odoo? Agents lose its tools and the saved API key is deleted from this PC. Nothing in your Odoo changes.")) void runNotice("odoo_remove", {}); }}>Remove</button>
      </div>
    </li></ul>}
    <ul className="connector-list">{list.map(item => <li key={item.id} className="connector-row" data-off={item.enabled ? "false" : "true"}>
      <div><strong>{item.label}</strong><small>{connectorTarget(item)}{item.has_token ? " · access token saved" : ""}</small></div>
      <div className="connector-actions">
        {item.sign_in && <button disabled={locked || busy} onClick={() => void runNotice("sign_in", { id: item.id })}>Sign in</button>}
        <button disabled={locked || busy} onClick={() => void run(() => call("toggle", { id: item.id, enabled: !item.enabled }), item.enabled ? "Turned off." : "Turned on.")}>{item.enabled ? "Turn off" : "Turn on"}</button>
        <button className="danger-action" disabled={locked || busy} onClick={() => { if (window.confirm(`Remove ${item.label}? Agents lose its tools and the saved token is deleted.`)) void run(() => call("remove", { id: item.id }), "Removed."); }}>Remove</button>
      </div>
    </li>)}</ul>
    {loaded && !hasSwiggy && !adding && <div className="connector-offer"><p><strong>Order food and groceries</strong> through your own Swiggy account, Cash on Delivery. Smara shows you the cart and asks before it places an order.</p>
      <button disabled={locked || busy} onClick={() => void run(() => call("add_swiggy"), "Swiggy added. Press Sign in on each one and sign in with your Swiggy number.")}>Add Swiggy</button></div>}
    {loaded && !hasZepto && !adding && <div className="connector-offer"><p><strong>Order groceries on Zepto</strong> through your own account. Pay in cash, by UPI or card link, or with Zepto Cash. Smara shows you the bill and asks before it places an order.</p>
      <button disabled={locked || busy} onClick={() => void run(() => call("add_zepto"), "Zepto added. Press Sign in and use your Zepto number.")}>Add Zepto</button></div>}
    {loaded && !odoo.connected && !addingOdoo && !adding && <div className="connector-offer"><p><strong>Your Odoo (version 19 or later)</strong>: leads, quotations, invoices, vendor bills, stock and purchase. Smara reads and saves drafts; confirming, posting and payments always ask you.</p>
      <button disabled={locked || busy} onClick={() => setAddingOdoo(true)}>Connect Odoo</button></div>}
    {addingOdoo && <form className="settings-form" aria-label="Connect Odoo" onSubmit={event => { event.preventDefault(); if (!odooIssue) void connectOdoo(); }}>
      <label>Odoo address<input value={odooForm.url} autoComplete="off" placeholder="https://yourcompany.odoo.com" onChange={event => setOdooForm({ ...odooForm, url: event.target.value })} /></label>
      <label>Database <small>(if your Odoo has more than one)</small><input value={odooForm.database} autoComplete="off" onChange={event => setOdooForm({ ...odooForm, database: event.target.value })} /></label>
      <label>API key<input type="password" value={odooForm.key} autoComplete="off" onChange={event => setOdooForm({ ...odooForm, key: event.target.value })} /></label>
      <label>Key good until <small>(optional; Odoo keys last at most 3 months)</small><input type="date" value={odooForm.keyUntil} onChange={event => setOdooForm({ ...odooForm, keyUntil: event.target.value })} /></label>
      <small>{odooIssue || "In Odoo: your name (top right) > Preferences > Account Security > New API Key. The key is kept encrypted on this PC and never shown again. Odoo Online needs the Custom plan for this."}</small>
      <div className="settings-actions"><button className="primary" disabled={busy || locked || !!odooIssue}>{busy ? "Checking…" : "Connect"}</button><button type="button" onClick={() => { setAddingOdoo(false); setOdooForm(ODOO_BLANK); }}>Cancel</button></div>
    </form>}
    {!adding ? <button className="primary" disabled={locked || busy} onClick={() => setAdding(true)}>Add a connector</button>
      : <form className="settings-form" onSubmit={event => { event.preventDefault(); if (!problem) void submit(); }}>
        <label>Name<input value={form.label} autoComplete="off" placeholder="Gmail" onChange={event => setForm({ ...form, label: event.target.value })} /></label>
        <label>Type<select value={form.kind} onChange={event => setForm({ ...form, kind: event.target.value as "http" | "stdio" })}><option value="http">Web address (recommended)</option><option value="stdio">Command on this PC</option></select></label>
        {form.kind === "http"
          ? <><label>Address<input value={form.url} autoComplete="off" placeholder="https://…/mcp" onChange={event => setForm({ ...form, url: event.target.value })} /></label>
            <label>Access token <small>(if the service gave you one)</small><input type="password" value={form.token} autoComplete="off" onChange={event => setForm({ ...form, token: event.target.value })} /></label></>
          : <><label>Command<input value={form.command} autoComplete="off" placeholder="npx" onChange={event => setForm({ ...form, command: event.target.value })} /></label>
            <label>Arguments<input value={form.args} autoComplete="off" placeholder="-y @modelcontextprotocol/server-github" onChange={event => setForm({ ...form, args: event.target.value })} /></label>
            <label>Secret setting name <small>(optional)</small><input value={form.envName} autoComplete="off" placeholder="GITHUB_TOKEN" onChange={event => setForm({ ...form, envName: event.target.value })} /></label>
            {form.envName.trim() && <label>Its value<input type="password" value={form.envValue} autoComplete="off" onChange={event => setForm({ ...form, envValue: event.target.value })} /></label>}</>}
        <small>{problem || "Tokens are kept encrypted on this PC and never shown again. Passwords for your accounts are never asked for here."}</small>
        <div className="settings-actions"><button className="primary" disabled={busy || locked || !!problem}>{busy ? "Connecting…" : "Connect"}</button><button type="button" onClick={() => { setAdding(false); setForm(BLANK); }}>Cancel</button></div>
      </form>}
  </section>;
}
