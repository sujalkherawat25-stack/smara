import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { channelLine, deskAlerts, deskTiles, groupWaiting, initial, type WaitingItem } from "../deskView";
import "./desk.css";

type Run = { occurrence: string; state: string; done: number; asked: number; failed: number; summary: string; skipped_occurrences: number };
export type Routine = { id: string; name: string; state: "draft" | "active" | "paused" | "revoked"; when: string; card: string; card_hash: string;
  system: boolean; runs: Run[] };
type Message = { id: string; kind: string; recipient: string; subject: string; state: string; detail: string; channel: string };
type Today = { summary: Record<string, number>; messages: Message[] };
export type DeskView = { employee: { id: string; name: string } | null; today: Today | null; routines: Routine[]; waiting: WaitingItem[] };

const MESSAGE_WORDS: Record<string, string> = { sent: "Sent", handed_over: "Ready for you on WhatsApp", asked: "Waits for you", unknown: "Not sure it went",
  failed: "Failed", skipped: "You said no", queued: "About to go", sending: "Going" };

/** A round on/off switch, like the phone's: on means the routine runs by itself. */
function Switch({ on, label, disabled, onChange }: { on: boolean; label: string; disabled: boolean; onChange: (on: boolean) => void }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} className="desk-switch" disabled={disabled} onClick={() => onChange(!on)}><span /></button>;
}

/** The client desk and its routines: a few numbers, what waits for the owner (grouped), new routines to approve, and the routines
 * that run by themselves with an on/off switch. Every button here is the owner's own click; a routine that sends anything runs only
 * after its card was approved. */
export default function RoutinesPanel({ onClose, onHire }: { onClose: () => void; onHire: () => void }) {
  const [view, setView] = useState<DeskView | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [checked, setChecked] = useState("");
  const [open, setOpen] = useState("");                     // the one waiting message shown in full
  const call = (action: string, values: Record<string, unknown> = {}) =>
    invoke<Record<string, unknown>>("native_manage", { request: { operation: "client_desk", action, ...values } });
  const load = async () => {
    try { setView(await call("view") as unknown as DeskView); setError(""); }
    catch { setError("Smara could not read the client desk. Try again in a moment."); }
  };
  useEffect(() => { void load(); }, []);
  const act = async (key: string, action: string, values: Record<string, unknown>, failure: string) => {
    setBusy(key);
    try {
      const result = await call(action, values);
      if (action === "check_now") setChecked(String(result.report ?? (result.skipped ? `Not run: ${result.skipped}.` : "")));
      await load();
    }
    catch (reason) { setError(`${failure} ${String(reason).replace(/^Error:\s*/, "").slice(0, 200)}`); }
    finally { setBusy(""); }
  };
  const stop = (routine: Routine, draft = false) => {
    if (!draft && !window.confirm(`Stop “${routine.name}” for good? It will not run again. You can teach it again any time.`)) return;
    void act(routine.id, "stop", { routine_id: routine.id }, draft ? "That could not be saved." : "It could not be stopped.");
  };
  const answer = (item: WaitingItem, allow: boolean, always = false) =>
    void act(item.id, "answer", { ask_id: item.id, allow, ...(always ? { always: true } : {}) }, allow ? "It could not be sent." : "That could not be saved.");

  const who = view?.employee?.name ?? "Your client desk employee";
  const drafts = (view?.routines ?? []).filter(routine => routine.state === "draft");
  const kept = (view?.routines ?? []).filter(routine => routine.state !== "draft" && routine.state !== "revoked");
  const groups = groupWaiting(view?.waiting ?? []);
  const summary = view?.today?.summary ?? {};

  return <section className="desk-page" aria-label="Client desk and routines">
    <div className="desk-inner">
      <header className="desk-header">
        {view?.employee && <span className="desk-avatar" aria-hidden="true">{initial(who)}</span>}
        <div className="desk-title">
          <h2>Client desk</h2>
          <p>{view?.employee ? `${who} checks your clients every morning. Nothing goes to a client unless you say yes, or a routine you approved covers it.`
            : "One client book, checked every morning."}</p>
        </div>
        <button className="desk-btn" onClick={onClose}>Done</button>
      </header>
      {error && <p className="native-error" role="alert">{error}</p>}

      {view && !view.employee && <div className="desk-card desk-empty">
        <span className="desk-empty-icon" aria-hidden="true">👥</span>
        <h3>Nobody keeps your client desk yet</h3>
        <p>Hire Tara (any business) or Dev (CA firm). They keep one client book, check it every morning and ask you before anything goes out.</p>
        <button className="desk-btn primary" onClick={onHire}>Hire someone</button>
      </div>}

      {view?.employee && view.today && <>
        <div className="desk-tiles">{deskTiles(summary).map(tile => <div key={tile.key} className="desk-tile" data-tone={tile.tone}>
          <strong>{tile.value}</strong><span>{tile.label}</span></div>)}</div>
        {deskAlerts(summary, who).length > 0 && <ul className="desk-alerts" aria-label="Needs a look">
          {deskAlerts(summary, who).map(alert => <li key={alert.key}>{alert.text}</li>)}</ul>}
        <div className="desk-check">
          <button className="desk-btn primary" disabled={!!busy} onClick={() => void act("check", "check_now", {}, "The check could not run.")}>
            {busy === "check" ? "Checking…" : "Check now"}</button>
          <small>It also runs by itself every morning.</small>
        </div>
        {checked && <div className="desk-card desk-report" aria-label="What the check found">
          <div className="desk-row-head"><strong>Check done</strong><button className="desk-link" onClick={() => setChecked("")}>Hide</button></div>
          <pre>{checked}</pre></div>}
      </>}

      {drafts.map(routine => <div key={routine.id} className="desk-card desk-new" aria-label={`New routine: ${routine.name}`}>
        <span className="desk-badge">New routine</span>
        <h3>Let {who} do this by itself?</h3>
        <p className="desk-sub">{routine.name} · {routine.when}</p>
        <pre className="desk-terms">{routine.card}</pre>
        <div className="desk-actions">
          <button className="desk-btn primary" disabled={!!busy} onClick={() => void act(routine.id, "approve", { routine_id: routine.id, card_hash: routine.card_hash }, "It could not be approved.")}>Yes, every time</button>
          <button className="desk-btn" disabled={!!busy} onClick={() => stop(routine, true)}>Not now</button>
        </div>
      </div>)}

      {groups.length > 0 && <section className="desk-section" aria-label="Waiting for you">
        <h3 className="desk-section-title">Waiting for you · {view?.waiting.length}</h3>
        {groups.map(group => <details key={group.kind} className="desk-group" open={groups.length === 1}>
          <summary><span>{group.title}</span><span className="desk-count">{group.items.length}</span></summary>
          <ul>{group.items.map(item => <li key={item.id} className="desk-item" data-open={open === item.id}>
            <div className="desk-item-line">
              <button className="desk-item-main" aria-expanded={open === item.id} onClick={() => setOpen(open === item.id ? "" : item.id)}>
                <strong>{item.client ?? "A client"}</strong>
                <small>{item.subject || channelLine(item)}</small>
              </button>
              {open !== item.id && <button className="desk-btn primary small" disabled={!!busy} onClick={() => answer(item, true)}>Send</button>}
            </div>
            {open === item.id && <div className="desk-item-more">
              <small className="desk-muted">{channelLine(item)} · Why it asks: {item.why}</small>
              {item.text && <pre className="desk-terms">{item.text}</pre>}
              <div className="desk-actions">
                <button className="desk-btn primary small" disabled={!!busy} onClick={() => answer(item, true)}>Send</button>
                {item.kind && item.kind !== "routine" && <button className="desk-btn small" disabled={!!busy} title="Sends this one, then shows you a card to make it a routine"
                  onClick={() => answer(item, true, true)}>Send, and always do this</button>}
                <button className="desk-btn small" disabled={!!busy} onClick={() => answer(item, false)}>Don't send</button>
              </div>
            </div>}
          </li>)}</ul>
        </details>)}
      </section>}

      {view?.employee && <section className="desk-section" aria-label="Routines">
        <h3 className="desk-section-title">Runs by itself</h3>
        {!kept.length && <p className="desk-muted">Nothing yet. Do a job once in {who}'s chat, then say “do this every Monday”, or press “Send, and always do this” on a message above.</p>}
        {!!kept.length && <ul className="desk-list">{kept.map(routine => <li key={routine.id} className="desk-routine" data-state={routine.state}>
          <div className="desk-item-line">
            <div className="desk-item-main static"><strong>{routine.name}</strong><small>{routine.state === "paused" ? "Paused" : routine.when}</small></div>
            <Switch on={routine.state === "active"} label={`${routine.name}: ${routine.state === "active" ? "on" : "paused"}`} disabled={!!busy}
              onChange={on => void act(routine.id, on ? "resume" : "pause", { routine_id: routine.id }, on ? "It could not be switched on." : "It could not be paused.")} />
          </div>
          <details className="desk-more"><summary>What it does every time</summary>
            <pre className="desk-terms">{routine.card}</pre>
            {routine.runs.length > 0 && <ul className="desk-runs">{routine.runs.map(run => <li key={run.occurrence}>
              {run.occurrence.replace("T", " ").slice(0, 16)} · {run.summary.split("\n")[0] || run.state}</li>)}</ul>}
            {!routine.system && <button className="desk-link danger" disabled={!!busy} onClick={() => stop(routine)}>Stop for good</button>}
          </details>
        </li>)}</ul>}
      </section>}

      {!!view?.today?.messages.length && <details className="desk-group desk-recent"><summary><span>Recent messages</span><span className="desk-count">{view.today.messages.length}</span></summary>
        <ul>{view.today.messages.map(message => <li key={message.id} className="desk-item"><div className="desk-item-line"><div className="desk-item-main static">
          <strong>{message.subject}</strong><small>{channelLine({ channel: message.channel, to: message.recipient })}</small></div>
          <span className="desk-state" data-state={message.state}>{MESSAGE_WORDS[message.state] ?? message.state}</span></div></li>)}</ul>
      </details>}
    </div>
  </section>;
}
