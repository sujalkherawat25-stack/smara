import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import "./learning.css";

type Run = { occurrence: string; state: string; done: number; asked: number; failed: number; summary: string; skipped_occurrences: number };
export type Routine = { id: string; name: string; state: "draft" | "active" | "paused" | "revoked"; when: string; card: string; card_hash: string;
  system: boolean; runs: Run[] };
type Waiting = { id: string; why: string; client?: string; to?: string; subject?: string; text?: string; kind?: string; channel?: string };
type Message = { id: string; kind: string; recipient: string; subject: string; state: string; detail: string; channel: string };
type Today = { summary: Record<string, number>; messages: Message[] };
export type DeskView = { employee: { id: string; name: string } | null; today: Today | null; routines: Routine[]; waiting: Waiting[] };

const STATE_WORDS: Record<Routine["state"], string> = { draft: "Waiting for your OK", active: "Running by itself", paused: "Paused", revoked: "Stopped" };
const MESSAGE_WORDS: Record<string, string> = { sent: "Sent", handed_over: "Ready for you to send on WhatsApp", asked: "Waits for you", unknown: "Not sure it went (not sent again)",
  failed: "Failed", skipped: "You said no", queued: "About to go", sending: "Going" };

/** The numbers on top of the page, in words. */
export function deskNumbers(summary: Record<string, number>): string[] {
  const rupees = (value: number) => `₹${Math.round(value).toLocaleString("en-IN")}`;
  return [
    `${summary.clients ?? 0} clients, ${summary.leads ?? 0} open leads`,
    `${summary.follow_ups_due ?? 0} follow-ups due`,
    `${summary.filings_this_week ?? 0} filings due this week${summary.filings_overdue ? `, ${summary.filings_overdue} late` : ""}`,
    `${summary.documents_missing ?? 0} documents still to come`,
    `${rupees(summary.fees_overdue ?? 0)} fees overdue`,
    ...(summary.conflicts ? [`${summary.conflicts} details to check`] : []),
    ...(summary.unknown_sends ? [`${summary.unknown_sends} message(s) may not have gone; Smara will not send them again`] : []),
  ];
}

/** The client desk and its routines: what runs by itself, what waits for the owner, and a button to pause or stop each routine.
 * Every button here is the owner's own click; a routine that sends anything runs only after its card was approved. */
export default function RoutinesPanel({ onClose, onHire }: { onClose: () => void; onHire: () => void }) {
  const [view, setView] = useState<DeskView | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [checked, setChecked] = useState("");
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
  const stop = (routine: Routine) => {
    if (!window.confirm(`Stop “${routine.name}” for good? It will not run again. You can teach it again any time.`)) return;
    void act(routine.id, "stop", { routine_id: routine.id }, "It could not be stopped.");
  };
  const who = view?.employee?.name ?? "Your client desk employee";
  // A routine waiting for the owner's OK comes first, above the messages waiting for them, so it is never below a long list.
  const drafts = (view?.routines ?? []).filter(routine => routine.state === "draft");
  const kept = (view?.routines ?? []).filter(routine => routine.state !== "draft");
  const routineItem = (routine: Routine) => <li key={routine.id} data-state={routine.state}>
      <div className="learned-head"><strong>{routine.name}</strong><small>{STATE_WORDS[routine.state]} · {routine.when}</small></div>
      {routine.state === "draft"
        ? <><pre className="desk-message">{routine.card}</pre>
            <div><button className="primary" disabled={!!busy} onClick={() => void act(routine.id, "approve", { routine_id: routine.id, card_hash: routine.card_hash }, "It could not be approved.")}>Yes, every time</button>
              <button className="text-button" disabled={!!busy} onClick={() => stop(routine)}>Not this one</button></div></>
        : <details><summary>What it does every time</summary><pre className="desk-message">{routine.card}</pre></details>}
      {routine.runs.length > 0 && <details><summary>Last runs</summary><ul>{routine.runs.map(run => <li key={run.occurrence}><small>{run.occurrence.replace("T", " ").slice(0, 16)} · {run.summary.split("\n")[0] || run.state}</small></li>)}</ul></details>}
      {routine.state !== "draft" && routine.state !== "revoked" && <div>
        {routine.state === "active"
          ? <button disabled={!!busy} onClick={() => void act(routine.id, "pause", { routine_id: routine.id }, "It could not be paused.")}>Pause</button>
          : <button disabled={!!busy} onClick={() => void act(routine.id, "resume", { routine_id: routine.id }, "It could not be resumed.")}>Resume</button>}
        {!routine.system && <button className="text-button" disabled={!!busy} onClick={() => stop(routine)}>Stop for good</button>}
      </div>}
    </li>;
  return <section className="learned-panel" aria-label="Client desk and routines">
    <header className="task-board-head"><div><h2>Client desk &amp; routines</h2></div><button onClick={onClose}>Back to chat</button></header>
    {error && <p className="native-error" role="alert">{error}</p>}
    {view && !view.employee && <p>Nobody keeps the client desk yet. <button className="text-button" onClick={onHire}>Hire Tara (client relations) or Dev (CA firm client desk)</button> to keep one client book that is checked every morning.</p>}
    {view?.employee && view.today && <>
      <p>{who} checks the client book every morning and sends you a short report. A message goes to a client only when you say yes, or under a routine you approved below.</p>
      <ul className="desk-numbers">{deskNumbers(view.today.summary).map(line => <li key={line}>{line}</li>)}</ul>
      <button disabled={!!busy} onClick={() => void act("check", "check_now", {}, "The check could not run.")}>{busy === "check" ? "Checking…" : "Run the daily check now"}</button>
      {checked && <pre className="desk-message" aria-label="What the check found">{checked}</pre>}
    </>}
    {!!drafts.length && <>
      <h3>New routine{drafts.length > 1 ? "s" : ""} waiting for your OK</h3>
      <ul className="learned-list">{drafts.map(routine => routineItem(routine))}</ul>
    </>}
    {!!view?.waiting.length && <>
      <h3>Waiting for you ({view.waiting.length})</h3>
      <ul className="learned-list">{view.waiting.map(item => <li key={item.id}>
        <div className="learned-head"><strong>{item.client ?? "A client"}</strong><small>{item.channel === "whatsapp" ? "WhatsApp" : "Email"} to {item.to}</small></div>
        <small>Why it asks: {item.why}</small>
        {item.text && <details><summary>See the message</summary>{item.subject && <p><b>{item.subject}</b></p>}<pre className="desk-message">{item.text}</pre></details>}
        <div>
          <button disabled={!!busy} onClick={() => void act(item.id, "answer", { ask_id: item.id, allow: true }, "It could not be sent.")}>Send</button>
          {item.kind && item.kind !== "routine" && <button disabled={!!busy} title="Sends this one, then shows you a routine card for this kind of message" onClick={() => void act(item.id, "answer", { ask_id: item.id, allow: true, always: true }, "It could not be sent.")}>Send, and do this every time</button>}
          <button className="text-button" disabled={!!busy} onClick={() => void act(item.id, "answer", { ask_id: item.id, allow: false }, "That could not be saved.")}>Don't send</button>
        </div>
      </li>)}</ul>
    </>}
    <h3>Routines</h3>
    {view && !view.routines.length && <p>No routines yet. Do a job once in {who}'s chat (each message asks you), then say “do this every Monday” and approve the card.</p>}
    <ul className="learned-list">{kept.map(routine => routineItem(routine))}</ul>
    {!!view?.today?.messages.length && <details><summary>Messages lately ({view.today.messages.length})</summary>
      <ul className="learned-list">{view.today.messages.map(message => <li key={message.id}><small>{MESSAGE_WORDS[message.state] ?? message.state} · {message.channel === "whatsapp" ? "WhatsApp" : "Email"} to {message.recipient} · {message.subject}</small></li>)}</ul>
    </details>}
  </section>;
}
