import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { activityLine, channelLine, dayLabel, deskAlerts, deskTiles, groupWaiting, initial, money, todayIso, type WaitingItem } from "../deskView";
import ClientPage from "./desk/ClientPage";
import ClientsTab from "./desk/ClientsTab";
import PipelineTab from "./desk/PipelineTab";
import { problemText, type Call, type Pipeline } from "./desk/types";
import "./desk.css";

type Run = { occurrence: string; state: string; done: number; asked: number; failed: number; summary: string; skipped_occurrences: number };
export type Routine = { id: string; name: string; state: "draft" | "active" | "paused" | "revoked"; when: string; card: string; card_hash: string;
  system: boolean; runs: Run[] };
type Message = { id: string; kind: string; recipient: string; subject: string; state: string; detail: string; channel: string };
type Today = { summary: Record<string, number>; messages: Message[] };
export type DeskView = { employee: { id: string; name: string } | null; today: Today | null; pipeline: Pipeline | null; routines: Routine[];
  waiting: WaitingItem[] };

const MESSAGE_WORDS: Record<string, string> = { sent: "Sent", handed_over: "Ready for you on WhatsApp", asked: "Waits for you", unknown: "Not sure it went",
  failed: "Failed", skipped: "You said no", queued: "About to go", sending: "Going" };
const TABS = [["today", "Today"], ["pipeline", "Pipeline"], ["clients", "Clients"], ["auto", "Automatic"]] as const;
type Tab = typeof TABS[number][0];

/** A round on/off switch, like the phone's. */
function Switch({ on, label, disabled, onChange }: { on: boolean; label: string; disabled: boolean; onChange: (on: boolean) => void }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} className="desk-switch" disabled={disabled} onClick={() => onChange(!on)}><span /></button>;
}

/** The client desk: what needs the owner today, the sales pipeline, everyone in the client book, and what runs by itself. Every
 * button here is the owner's own click; a routine that sends anything runs only after its card was approved. */
export default function RoutinesPanel({ onClose, onHire }: { onClose: () => void; onHire: () => void }) {
  const [view, setView] = useState<DeskView | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [checked, setChecked] = useState("");
  const [open, setOpen] = useState("");                     // the one waiting message shown in full
  const [tab, setTab] = useState<Tab>("today");
  const [person, setPerson] = useState("");                 // the client page open over the tabs
  const call: Call = <T,>(action: string, values: Record<string, unknown> = {}) =>
    invoke<T>("native_manage", { request: { operation: "client_desk", action, ...values } });
  const load = async () => {
    try { setView(await call<DeskView>("view")); setError(""); }
    catch { setError("Smara could not read the client desk. Try again in a moment."); }
  };
  useEffect(() => { void load(); }, []);
  const act = async (key: string, action: string, values: Record<string, unknown>, failure: string) => {
    setBusy(key);
    try {
      const result = await call<Record<string, unknown>>(action, values);
      if (action === "check_now") setChecked(String(result.report ?? (result.skipped ? `Not run: ${result.skipped}.` : "")));
      await load();
      return true;
    }
    catch (reason) { setError(`${failure} ${problemText(reason)}`); return false; }
    finally { setBusy(""); }
  };
  const stop = (routine: Routine, draft = false) => {
    if (!draft && !window.confirm(`Stop “${routine.name}” for good? It will not run again. You can teach it again any time.`)) return;
    void act(routine.id, "stop", { routine_id: routine.id }, draft ? "That could not be saved." : "It could not be stopped.");
  };
  const answer = (item: WaitingItem, allow: boolean, always = false) =>
    void act(item.id, "answer", { ask_id: item.id, allow, ...(always ? { always: true } : {}) }, allow ? "It could not be sent." : "That could not be saved.");
  const setting = (values: Record<string, unknown>) => void act("settings", "settings", values, "That could not be changed.");

  const who = view?.employee?.name ?? "Your client desk employee";
  const drafts = (view?.routines ?? []).filter(routine => routine.state === "draft");
  const kept = (view?.routines ?? []).filter(routine => routine.state !== "draft" && routine.state !== "revoked");
  const groups = groupWaiting(view?.waiting ?? []);
  const summary = view?.today?.summary ?? {};
  const pipeline = view?.pipeline ?? null;
  const today = todayIso();
  const openPerson = (id: string) => { setPerson(id); setError(""); };

  return <section className="desk-page" aria-label="Client desk and routines">
    <div className="desk-inner">
      {!person && <header className="desk-header">
        {view?.employee && <span className="desk-avatar" aria-hidden="true">{initial(who)}</span>}
        <div className="desk-title">
          <h2>Client desk</h2>
          <p>{view?.employee ? `${who} looks after your enquiries and clients. Nothing goes to anyone unless you say yes, or a routine you approved covers it.`
            : "One client book, checked every morning."}</p>
        </div>
        <button className="desk-btn" onClick={onClose}>Done</button>
      </header>}
      {error && <p className="native-error" role="alert">{error}</p>}

      {view && !view.employee && <div className="desk-card desk-empty">
        <span className="desk-empty-icon" aria-hidden="true">👥</span>
        <h3>Nobody keeps your client desk yet</h3>
        <p>Hire Tara (any business) or Dev (CA firm). They pick up enquiries, follow them up, keep one client book and ask you before anything goes out.</p>
        <button className="desk-btn primary" onClick={onHire}>Hire someone</button>
      </div>}

      {view?.employee && person && <ClientPage id={person} call={call} onBack={() => { setPerson(""); void load(); }} onClose={onClose} />}

      {view?.employee && !person && <>
        <nav className="desk-tabs" role="tablist" aria-label="Client desk pages">
          {TABS.map(([key, title]) => <button key={key} role="tab" aria-selected={tab === key} className="desk-tab" onClick={() => setTab(key)}>
            {title}{key === "today" && view.waiting.length > 0 ? <span className="desk-count">{view.waiting.length}</span> : null}</button>)}
        </nav>

        {(tab === "today" || tab === "auto") && drafts.map(routine => <div key={routine.id} className="desk-card desk-new" aria-label={`New routine: ${routine.name}`}>
          <span className="desk-badge">New routine</span>
          <h3>Let {who} do this by itself?</h3>
          <p className="desk-sub">{routine.name} · {routine.when}</p>
          <pre className="desk-terms">{routine.card}</pre>
          <div className="desk-actions">
            <button className="desk-btn primary" disabled={!!busy} onClick={() => void act(routine.id, "approve", { routine_id: routine.id, card_hash: routine.card_hash }, "It could not be approved.")}>Yes, every time</button>
            <button className="desk-btn" disabled={!!busy} onClick={() => stop(routine, true)}>Not now</button>
          </div>
        </div>)}

        {tab === "today" && <>
          {view.today && <div className="desk-tiles">{deskTiles(summary).map(tile => <div key={tile.key} className="desk-tile" data-tone={tile.tone}>
            <strong>{tile.value}</strong><span>{tile.label}</span></div>)}</div>}
          {deskAlerts(summary, who).length > 0 && <ul className="desk-alerts" aria-label="Needs a look">
            {deskAlerts(summary, who).map(alert => <li key={alert.key}>{alert.text}</li>)}</ul>}

          {groups.length > 0 && <section className="desk-section" aria-label="Waiting for you">
            <h3 className="desk-section-title">Waiting for your OK · {view.waiting.length}</h3>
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

          {pipeline && <section className="desk-section" aria-label="Deal with first">
            <h3 className="desk-section-title">Deal with first</h3>
            {!pipeline.today.length && <p className="desk-muted">Nothing is due today.</p>}
            {!!pipeline.today.length && <ul className="desk-list">{pipeline.today.slice(0, 8).map(item => <li key={item.client + item.follow_up + item.kind} className="desk-item">
              <div className="desk-item-line">
                <button className="desk-item-main" onClick={() => openPerson(item.client)}>
                  <strong>{item.name}</strong>
                  <small data-tone={item.late || item.kind === "stale" ? "warn" : undefined}>
                    {activityLine(item.kind, item.what)}{item.kind === "stale" ? "" : ` · ${dayLabel(item.due, today)}${item.at ? ` ${item.at}` : ""}`}</small>
                </button>
                {item.worth > 0 && <span className="desk-money" title="Likely value">{money(item.worth)}</span>}
                {item.follow_up && <button className="desk-btn small" disabled={!!busy}
                  onClick={() => void act(item.follow_up, "done", { follow_up: item.follow_up }, "That could not be saved.")}>Done</button>}
              </div></li>)}</ul>}
          </section>}

          <div className="desk-check">
            <button className="desk-btn" disabled={!!busy} onClick={() => void act("check", "check_now", {}, "The check could not run.")}>
              {busy === "check" ? "Checking…" : "Check now"}</button>
            <small>It also runs by itself every morning.</small>
          </div>
          {checked && <div className="desk-card desk-report" aria-label="What the check found">
            <div className="desk-row-head"><strong>Check done</strong><button className="desk-link" onClick={() => setChecked("")}>Hide</button></div>
            <pre>{checked}</pre></div>}

          {!!view.today?.messages.length && <details className="desk-group desk-recent"><summary><span>Recent messages</span><span className="desk-count">{view.today.messages.length}</span></summary>
            <ul>{view.today.messages.map(message => <li key={message.id} className="desk-item"><div className="desk-item-line"><div className="desk-item-main static">
              <strong>{message.subject}</strong><small>{channelLine({ channel: message.channel, to: message.recipient })}</small>
              {message.state === "handed_over" && whatsappLink(message.detail) && <button className="desk-link"
                onClick={() => void invoke("native_open_url", { url: whatsappLink(message.detail) }).catch(() => setError("WhatsApp could not be opened."))}>Open in WhatsApp</button>}</div>
              <span className="desk-state" data-state={message.state}>{MESSAGE_WORDS[message.state] ?? message.state}</span></div></li>)}</ul>
          </details>}
        </>}

        {tab === "pipeline" && pipeline && <PipelineTab pipeline={pipeline} busy={!!busy} onOpen={openPerson}
          onAdd={values => act("add_lead", "add_lead", values, "The lead could not be added.")}
          onMerge={(keep, other, question) => { if (window.confirm(question)) void act("merge", "merge", { keep, other }, "They could not be merged."); }} />}

        {tab === "clients" && <ClientsTab call={call} onOpen={openPerson} />}

        {tab === "auto" && <>
          {pipeline && <ul className="desk-list" aria-label="What happens by itself">
            <li className="desk-item"><div className="desk-item-line">
              <div className="desk-item-main static"><strong>Pick up enquiries from my email</strong>
                <small className="wrap">Reads mail that arrives from now on. New enquiries become leads and replies go on the person's page.</small>
                {pipeline.settings.inbox_error && <small className="wrap" data-tone="warn">{pipeline.settings.inbox_error}</small>}</div>
              <Switch on={pipeline.settings.read_email} label="Pick up enquiries from my email" disabled={!!busy} onChange={on => setting({ read_email: on })} />
            </div></li>
            <li className="desk-item"><div className="desk-item-line">
              <div className="desk-item-main static"><strong>Follow up by itself</strong>
                <small className="wrap">New enquiries and quotations get a follow-up plan that stops when they reply. Each message still needs your OK or a routine.</small></div>
              <Switch on={pipeline.settings.auto_plans} label="Follow up by itself" disabled={!!busy} onChange={on => setting({ auto_plans: on })} />
            </div></li>
          </ul>}
          <section className="desk-section" aria-label="Routines">
            <h3 className="desk-section-title">Routines you approved</h3>
            {!kept.length && <p className="desk-muted">None yet. Press “Send, and always do this” on a waiting message, or tell {who} in chat “do this every Monday”.</p>}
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
          </section>
        </>}
      </>}
    </div>
  </section>;
}

/** The tap-to-send link inside a handed-over message's note (only a wa.me address). */
function whatsappLink(detail: string): string {
  return /https:\/\/wa\.me\/91\d{10}\?text=[^\s)]+/.exec(detail ?? "")?.[0] ?? "";
}
