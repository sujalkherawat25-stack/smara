import { useEffect, useState } from "react";
import { nativeAccountMemory, nativeProbe, nativeSettings, type NativeSetup } from "./nativeApi";

type Props = { setup: NativeSetup; locked: boolean; onUpdate: (value: NativeSetup) => void; onPendingChange: (value: boolean) => void };

/** A saved Syntarus key (Advanced) is always on: saving a key connects and enables it in one step, and a saved key is
 *  switched back on by the app if something turned memory off. There is no second switch to forget about. */
export function memoryShouldBeOn(memory?: { enabled: boolean; configured: boolean }): boolean {
  return !!memory?.configured && !memory.enabled;
}

/** The one line at the top of the Memory page, in plain words. */
export function memoryLine(memory?: NativeSetup["memory"]): { on: boolean; text: string } {
  if (memory?.via === "key") return { on: true, text: "On · using your own Syntarus key (Advanced)" };
  if (memory?.via === "smara") return { on: true, text: "On · with your Smara account" };
  if (memory?.account?.signed_in) return { on: false, text: "Off · Smara does not remember your Desktop chats" };
  return { on: false, text: "Sign in to Smara to turn memory on" };
}

export default function NativeMemorySettings({ setup, locked, onUpdate, onPendingChange }: Props) {
  const [secret, setSecret] = useState("");
  const [scope, setScope] = useState<"project" | "personal">(setup.memory?.scope ?? "project");
  const [identity, setIdentity] = useState(setup.memory?.user_id ?? "");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => { setScope(setup.memory?.scope ?? "project"); setIdentity(setup.memory?.user_id ?? ""); }, [setup.memory?.scope, setup.memory?.user_id]);
  const disabled = locked || pending;
  const connected = !!setup.memory?.configured;
  const account = setup.memory?.account;
  const line = memoryLine(setup.memory);
  const busy = async (work: () => Promise<string>) => {
    if (disabled) return;
    setPending(true); onPendingChange(true); setError(""); setNotice("");
    try { setNotice(await work()); } catch (reason) { setError(String(reason)); }
    finally { setSecret(""); setPending(false); onPendingChange(false); }
  };
  const run = async (action: "save" | "probe" | "remove") => {
    if (disabled) return;
    if (action === "probe" && !window.confirm("Send one fixed synthetic search query to Syntarus? No personal conversation, project files or memory writes are included. Provider usage may be charged.")) return;
    if (action === "remove" && !window.confirm("Disconnect Syntarus? The saved key is removed and memory stops. Local history and memories already stored at Syntarus are kept.")) return;
    await busy(async () => {
      if (action === "probe") return (await nativeProbe("test_memory")).detail ?? "Syntarus responded.";
      onUpdate(await nativeSettings(action === "save" ? "save_memory" : "delete_credential", action === "save" ? { secret, memory: { enabled: true, scope, user_id: identity } } : { name: "SYNTARUS_API_KEY" }));
      return action === "save" ? "Syntarus memory is on. Smara now remembers across chats." : "Disconnected. Local history and stored memories were kept.";
    });
  };
  const switchAccount = (on: boolean) => busy(async () => {
    await nativeAccountMemory("set", on);
    onUpdate(await nativeSettings());
    return on ? "Memory is on. Smara remembers your Desktop chats and what it knows from your WhatsApp/Telegram chat." : "Memory is off. New Desktop chats are not remembered.";
  });
  const forget = () => {
    if (!window.confirm("Erase everything this PC saved to your Smara memory? This cannot be undone.")) return;
    void busy(async () => { await nativeAccountMemory("forget"); return "Everything this PC saved to your Smara memory was erased."; });
  };
  return <div className="set-page">
    <header><h2>Memory</h2><p>Smara remembers your preferences, decisions and past chats, and recalls them before answering. It comes with your Smara account, so there is nothing to set up.</p></header>
    {error && <p role="alert" className="native-error">{error}</p>}{notice && <p role="status" className="settings-notice">{notice}</p>}
    <div className="set-group">
      <div className="set-row">
        <div><strong>Smara memory</strong><small className={`set-state ${line.on ? "ok" : "attention"}`}>{line.text}</small></div>
        {account?.signed_in && setup.memory?.via !== "key" && <label className="set-switch"><input type="checkbox" aria-label="Smara memory" disabled={disabled} checked={!!account.on} onChange={event => void switchAccount(event.target.checked)} /><span /></label>}
      </div>
      {account?.signed_in && <div className="set-row"><div><small>Each finished chat turn is saved to your Smara memory after passwords, keys, card numbers and one-time codes are removed. The same memory helps Smara on WhatsApp and Telegram.</small></div>
        <button type="button" className="text-button" disabled={disabled} onClick={forget}>Forget what this PC saved</button></div>}
    </div>
    <details className="set-group set-advanced"><summary>Advanced <small>use your own Syntarus key instead</small></summary>
      <form onSubmit={event => { event.preventDefault(); void run("save"); }}>
        <div className="set-row">
          <div><strong>Your own Syntarus key</strong><small className={`set-state ${connected && setup.memory?.enabled ? "ok" : "attention"}`}>{connected && setup.memory?.enabled ? "On" : connected ? "Connected, starting…" : "Add your key to turn it on"}</small></div>
          {connected && <div className="set-actions"><button type="button" disabled={disabled} onClick={() => void run("probe")}>Test connection</button><button type="button" className="danger-action" disabled={disabled} onClick={() => void run("remove")}>Disconnect</button></div>}
        </div>
        <div className="set-row stack">
          <label>Syntarus project key<input aria-label="Syntarus project key" type="password" autoComplete="off" disabled={disabled} value={secret} onChange={event => setSecret(event.target.value)} placeholder={connected ? "Saved. Paste a new key to replace it" : "sk_mem_…"} /></label>
          <small>Only if you have your own Syntarus account. When a key is saved, Smara uses it instead of your Smara account's memory. Encrypted on this PC with Windows DPAPI; never shown again or sent to a model.</small>
          <div className="set-actions"><button className="primary" disabled={disabled || !secret.trim()}>{connected ? "Replace key" : "Connect Syntarus"}</button></div>
        </div>
      </form>
      <div className="set-row stack"><label>Memory scope<select aria-label="Conversation memory scope" disabled={disabled} value={scope} onChange={event => setScope(event.target.value as "project" | "personal")}><option value="project">Separate memory for each project</option><option value="personal">Personal memory shared across my projects</option></select></label>
        <label>Memory user ID<input aria-label="Syntarus memory user ID" disabled={disabled} value={identity} onChange={event => setIdentity(event.target.value)} placeholder="Created automatically when you connect" /></label>
        <small>Use an existing Syntarus user ID to recall its history. Changing the ID or scope does not migrate memories or pending writes.</small>
        <div className="set-actions"><button type="button" disabled={disabled || !connected} onClick={() => void run("save")}>Save scope and ID</button></div></div>
      <div className="set-row stack"><strong>Status</strong>
        <small>{setup.memory?.detail ?? "Add a Syntarus key to get started."}</small>
        {setup.memory?.last_activity && <small role="status">{setup.memory.last_activity.detail} · {new Date(setup.memory.last_activity.updated * 1000).toLocaleString()}</small>}
        <small>Pending {(setup.memory?.writes.pending ?? 0) + (setup.memory?.writes.submitted ?? 0)} · processed {setup.memory?.writes.succeeded ?? 0} · failed {setup.memory?.writes.failed ?? 0}. A queued write is not a processed memory; Syntarus ingests asynchronously.</small></div>
      <div className="set-row stack"><strong>Skills</strong>
        <small>Reusable workflows live in <code>&lt;skill-name&gt;/SKILL.md</code> with name and description frontmatter; the native loader finds them when needed.</small>
        {(setup.skills_roots ?? []).map(root => <small className="endpoint" key={root}>{root}</small>)}</div>
    </details>
    <small className="set-footnote">Recalled memory goes to your chosen model with your message, so avoid pasting secrets into chat. Existing history is not bulk-uploaded.</small>
  </div>;
}
