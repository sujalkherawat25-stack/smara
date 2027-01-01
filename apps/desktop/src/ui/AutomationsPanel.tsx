import { useEffect, useMemo, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import type { AgentRoster } from "../agents";
import { ago, arrivalName, counted, FILE_GROUPS, KIND_WORDS, toggleGroup, triggerStatus, triggerTask, triggerWhen, type Trigger, type TriggerKind } from "../automations";
import { MANAGER_ID, routineLine, type Routine } from "../team";
import "./desk.css";
import "./automations.css";
import { STILL_ASKS } from "../askCard";

type TriggerList = { triggers: Trigger[]; odoo_records: Record<string, string>; file_types: string[] };
type Mandate = { id: string; employee: string; skill_name: string; state: string; card: string; card_hash: string; approved_at?: number | null };
type Learned = { agent_id: string; agent_name: string; name: string; when: string; steps: string[]; uses: number; shared?: boolean };
type SkillName = { name: string; built_in?: boolean };

const manage = <T,>(request: Record<string, unknown>) => invoke<T>("native_manage", { request });
const reason = (error: unknown) => String(error).replace(/^Error:\s*/, "").slice(0, 240);
const MANDATE_WORDS: Record<string, string> = { offered: "Waiting for your OK", active: "Runs by itself", paused: "Paused", declined: "You said no" };

function Switch({ on, label, disabled, onChange }: { on: boolean; label: string; disabled: boolean; onChange: (on: boolean) => void }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} className="desk-switch" disabled={disabled} onClick={() => onChange(!on)}><span /></button>;
}

const EMPTY_FORM = { kind: "folder" as TriggerKind, employee: "", folder: "", subfolders: false, types: ["pdf"] as string[], from: "", subject: "",
  attachments_only: true, odoo_record: "bill", task: "", skill: "", per_day: 20 };

/** Automations: everything the team does by itself, in one place. What starts a job when something arrives, what runs on a
 * clock, the skills that became routines, and the skills everyone shares. Every switch here is the owner's own tap. */
export default function AutomationsPanel({ roster, workspace, onClose, onDesk, onOpenAgent }: { roster: AgentRoster; workspace: string; onClose: () => void; onDesk: () => void; onOpenAgent: (id: string) => void }) {
  const [triggers, setTriggers] = useState<TriggerList | null>(null);
  const [routines, setRoutines] = useState<Routine[]>([]);
  const [mandates, setMandates] = useState<Mandate[]>([]);
  const [shared, setShared] = useState<Learned[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [skills, setSkills] = useState<SkillName[]>([]);
  const employees = useMemo(() => roster.roster.filter(agent => agent.id !== MANAGER_ID), [roster]);
  const nameOf = (id: string) => roster.roster.find(agent => agent.id === id)?.name ?? (id === MANAGER_ID ? "Smara" : id);

  const load = async () => {
    const [t, r, m, l] = await Promise.allSettled([
      manage<TriggerList>({ operation: "triggers", action: "list" }),
      manage<{ schedules?: Routine[] }>({ operation: "background", action: "status" }),
      manage<{ mandates?: Mandate[] }>({ operation: "agents", action: "mandates" }),
      manage<{ learned?: Learned[] }>({ operation: "agents", action: "skills_learned" })]);
    if (t.status === "fulfilled") setTriggers(t.value); else setError("Smara could not read the automations. Try again in a moment.");
    if (r.status === "fulfilled") setRoutines(r.value.schedules ?? []);
    if (m.status === "fulfilled") setMandates((m.value.mandates ?? []).filter(item => item.state !== "revoked"));
    if (l.status === "fulfilled") setShared((l.value.learned ?? []).filter(item => item.shared));
  };
  useEffect(() => {
    void load();
    const timer = setInterval(() => { if (document.visibilityState !== "hidden") void load(); }, 10000);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    if (!form.employee) { setSkills([]); return; }
    void manage<{ skills?: SkillName[] }>({ operation: "agents", action: "skills", agent_id: form.employee })
      .then(value => setSkills(value.skills ?? [])).catch(() => setSkills([]));
  }, [form.employee]);

  const run = async (key: string, request: Record<string, unknown>, failure: string, done = "") => {
    setBusy(key); setError(""); setNote("");
    try { await manage(request); if (done) setNote(done); await load(); return true; }
    catch (problem) { setError(`${failure} ${reason(problem)}`); return false; }
    finally { setBusy(""); }
  };
  const trigger = (item: Trigger, action: string) => run(item.id, { operation: "triggers", action, id: item.id },
    action === "check_now" ? "It could not look now." : "That could not be changed.", action === "check_now" ? `Looked for ${item.when.replace(/^a new /, "new ")} just now.` : "");
  const add = async () => {
    const values: Record<string, unknown> = { operation: "triggers", action: "add", kind: form.kind, employee: form.employee, task: form.task,
      skill: form.skill, per_day: form.per_day, workspace };
    if (form.kind === "folder") Object.assign(values, { folder: form.folder, subfolders: form.subfolders, file_types: form.types });
    if (form.kind === "email") Object.assign(values, { from: form.from, subject: form.subject, attachments_only: form.attachments_only, file_types: form.types });
    if (form.kind === "odoo") Object.assign(values, { odoo_record: form.odoo_record });
    if (await run("add", values, "It could not be started.", `${nameOf(form.employee)} will start on it by itself from now on.`)) {
      setAdding(false); setForm(EMPTY_FORM);
    }
  };

  const live = (triggers?.triggers ?? []).filter(item => item.state !== "stopped");
  const clock = routines.filter(item => item.max_runs !== 1 || item.watch);
  const started = live.reduce((sum, item) => sum + item.fires, 0);
  const running = mandates.filter(item => item.state === "active").length;
  const types = triggers?.file_types ?? ["pdf", "xlsx", "csv", "docx", "jpg", "png"];

  return <section className="desk-page automations-page" aria-label="Automations">
    <div className="desk-inner">
      <header className="desk-header">
        <span className="desk-avatar automations-avatar" aria-hidden="true">⚡</span>
        <div className="desk-title">
          <h2>Automations</h2>
          <p>What your team does by itself, while Smara is open on this PC. If the PC is off when a routine is due, Smara on your phone tells you it did not run, as long as this PC is connected to it. {STILL_ASKS}</p>
        </div>
        <button className="desk-btn" onClick={onClose}>Done</button>
      </header>

      <div className="desk-tiles">
        <div className="desk-tile"><strong>{live.filter(item => item.state === "active").length}</strong><span>watching for something</span></div>
        <div className="desk-tile"><strong>{clock.filter(item => item.enabled).length}</strong><span>on a schedule</span></div>
        <div className="desk-tile"><strong>{running}</strong><span>{running === 1 ? "skill that runs by itself" : "skills that run by themselves"}</span></div>
        <div className="desk-tile"><strong>{started}</strong><span>{started === 1 ? "job" : "jobs"} started by something arriving</span></div>
      </div>

      {error && <p className="native-error" role="alert">{error}</p>}
      {note && <p className="automations-note" role="status">{note}</p>}

      <section className="desk-section" aria-label="Starts when something arrives">
        <div className="automations-head">
          <h3 className="desk-section-title">Starts when something arrives</h3>
          {!adding && <button className="desk-btn primary small" disabled={!employees.length} title={employees.length ? "" : "Hire an employee first"}
            onClick={() => { setAdding(true); setForm({ ...EMPTY_FORM, employee: employees[0]?.id ?? "" }); }}>New</button>}
        </div>
        {adding && <form className="desk-card desk-new automations-form" onSubmit={event => { event.preventDefault(); void add(); }}>
          <span className="desk-badge">New automation</span>
          <fieldset className="automations-kinds"><legend>When this arrives</legend>
            {(Object.keys(KIND_WORDS) as TriggerKind[]).map(kind => <button type="button" key={kind} aria-pressed={form.kind === kind} className="automations-kind"
              onClick={() => setForm({ ...form, kind })}><span aria-hidden="true">{KIND_WORDS[kind].icon}</span>{KIND_WORDS[kind].title}</button>)}
          </fieldset>
          {form.kind === "folder" && <>
            <label>Folder on this PC<input required value={form.folder} placeholder="For example: D:\Bills\Incoming" onChange={event => setForm({ ...form, folder: event.target.value })} /></label>
            <label className="check"><input type="checkbox" checked={form.subfolders} onChange={event => setForm({ ...form, subfolders: event.target.checked })} />Also look in its subfolders</label>
          </>}
          {form.kind === "email" && <>
            <div className="form-pair">
              <label>From (optional)<input value={form.from} placeholder="gst.gov.in or a person's address" onChange={event => setForm({ ...form, from: event.target.value })} /></label>
              <label>Subject has (optional)<input value={form.subject} placeholder="For example: notice" onChange={event => setForm({ ...form, subject: event.target.value })} /></label>
            </div>
            <label className="check"><input type="checkbox" checked={form.attachments_only} onChange={event => setForm({ ...form, attachments_only: event.target.checked })} />Only emails with a file attached</label>
          </>}
          {(form.kind === "folder" || (form.kind === "email" && form.attachments_only)) && <fieldset className="automations-types"><legend>Kinds of file</legend>
            {FILE_GROUPS.filter(group => group.types.some(type => types.includes(type))).map(group => {
              const own = group.types.filter(type => types.includes(type));
              return <button type="button" key={group.label} className="automations-type" aria-pressed={own.every(type => form.types.includes(type))}
                title={own.map(type => `.${type}`).join(" ")} onClick={() => setForm({ ...form, types: toggleGroup(form.types, own) })}>{group.label}</button>;
            })}
          </fieldset>}
          {form.kind === "odoo" && <label>Which record<select value={form.odoo_record} onChange={event => setForm({ ...form, odoo_record: event.target.value })}>
            {Object.entries(triggers?.odoo_records ?? { bill: "vendor bill" }).map(([key, words]) => <option key={key} value={key}>A new {words}</option>)}</select></label>}
          <div className="form-pair">
            <label>Who does the job<select value={form.employee} onChange={event => setForm({ ...form, employee: event.target.value, skill: "" })}>
              {employees.map(agent => <option key={agent.id} value={agent.id}>{agent.icon} {agent.name} · {agent.role}</option>)}</select></label>
            <label>The way they do it<select value={form.skill} onChange={event => setForm({ ...form, skill: event.target.value })}>
              <option value="">Their own judgement</option>
              {skills.map(skill => <option key={skill.name} value={skill.name}>Skill: {skill.name}</option>)}</select></label>
          </div>
          <label>What should they do with it?<textarea required rows={3} value={form.task} placeholder="For example: Read each bill, enter it as a draft bill in Odoo, and tell me the total"
            onChange={event => setForm({ ...form, task: event.target.value })} /></label>
          <label className="automations-perday">At most<input type="number" min={1} max={100} value={form.per_day} onChange={event => setForm({ ...form, per_day: Number(event.target.value) || 1 })} />jobs a day</label>
          <p className="desk-muted">What is there already is left alone; only new items start a job, up to 10 in one job. Smara looks every few seconds for files, every 2 minutes for email and every 5 minutes in Odoo, without using AI until something arrives.</p>
          <div className="desk-actions">
            <button className="desk-btn primary" disabled={busy === "add" || !form.employee || !form.task.trim() || (form.kind === "folder" && !form.folder.trim())}>Start watching</button>
            <button type="button" className="desk-btn" onClick={() => setAdding(false)}>Cancel</button>
          </div>
        </form>}
        {!live.length && !adding && <div className="desk-card desk-empty"><span className="desk-empty-icon" aria-hidden="true">📥</span>
          <p>Nothing yet. Press New, or say it in chat: “whenever a bill lands in D:\Bills, have Isha enter it”.</p></div>}
        {!!live.length && <ul className="desk-list automations-list">{live.map(item => {
          const status = triggerStatus(item);
          return <li key={item.id} className="desk-routine automations-item" data-state={item.state}>
            <div className="desk-item-line">
              <span className="automations-icon" aria-hidden="true">{KIND_WORDS[item.kind]?.icon ?? "⚡"}</span>
              <div className="automations-main">
                <strong title={item.source?.folder || undefined}>When {triggerWhen(item)}</strong>
                <span className="automations-task">{triggerTask(item)}</span>
                <small className="automations-status" data-tone={status.tone}>{status.text}
                  {status.tone === "warn" && item.last_job && <> · <button type="button" className="desk-link inline" onClick={() => onOpenAgent(item.employee)}>Open {item.employee_name}'s chat</button></>}</small>
                {item.skill && <small className="desk-muted">Follows the skill “{item.skill}” · at most {item.per_day} jobs a day</small>}
              </div>
              <Switch on={item.state === "active"} label={`${item.name}: ${item.state === "active" ? "on" : "off"}`} disabled={!!busy}
                onChange={on => void trigger(item, on ? "resume" : "pause")} />
            </div>
            <div className="desk-actions automations-actions">
              <button className="desk-link" disabled={!!busy || item.state !== "active"} onClick={() => void trigger(item, "check_now")}>Look now</button>
              <button className="desk-link danger" disabled={!!busy} onClick={() => { if (window.confirm(`Stop “${item.name}” for good? Nothing new will start a job. Jobs it already started carry on.`)) void trigger(item, "stop"); }}>Stop for good</button>
            </div>
            {!!item.recent.length && <details className="automations-recent"><summary>What came in ({item.recent.length})</summary>
              <ul>{item.recent.map(entry => <li key={entry.label + entry.at}><span title={entry.label}>{arrivalName(entry.label)}</span><small>{ago(entry.at)}</small></li>)}</ul></details>}
          </li>;
        })}</ul>}
      </section>

      <section className="desk-section" aria-label="On a schedule">
        <div className="automations-head"><h3 className="desk-section-title">On a schedule</h3>
          <button className="desk-link" onClick={onDesk}>Client desk routines →</button></div>
        {!clock.length ? <p className="desk-muted">None. Say “every Monday at 10, send me the sales report” in chat.</p>
          : <ul className="desk-list">{clock.map(item => <li key={item.id} className="desk-routine">
            <div className="desk-item-line">
              <div className="automations-main"><strong>{routineLine(item)}</strong><small className="desk-muted">{nameOf(item.spec?.agent_id || MANAGER_ID)}</small></div>
              <Switch on={!!item.enabled} label={`${item.name}: ${item.enabled ? "on" : "off"}`} disabled={!!busy}
                onChange={on => void run(item.id, { operation: "background", action: on ? "enable" : "pause", id: item.id }, "That could not be changed.")} />
            </div>
          </li>)}</ul>}
      </section>

      <section className="desk-section" aria-label="Skills that run by themselves">
        <h3 className="desk-section-title">Skills that run by themselves</h3>
        {!mandates.length ? <p className="desk-muted">After a skill runs cleanly three times, Smara offers to let it run with one OK instead of a card at every step. Offers show up here.</p>
          : <ul className="desk-list">{mandates.map(item => <li key={item.id} className="desk-routine">
            <div className="desk-item-line">
              <div className="automations-main"><strong>{item.skill_name}</strong><small className="desk-muted">{nameOf(item.employee)} · {MANDATE_WORDS[item.state] ?? item.state}</small></div>
              {(item.state === "active" || item.state === "paused") && <Switch on={item.state === "active"} label={`${item.skill_name}: ${item.state === "active" ? "on" : "off"}`} disabled={!!busy}
                onChange={on => void run(item.id, { operation: "agents", action: "mandate_state", id: item.id, state: on ? "active" : "paused" }, "That could not be changed.")} />}
            </div>
            {item.state === "offered" && <>
              <pre className="desk-terms">{item.card}</pre>
              <div className="desk-actions">
                <button className="desk-btn primary small" disabled={!!busy} onClick={() => void run(item.id, { operation: "agents", action: "mandate_approve", id: item.id, card_hash: item.card_hash }, "It could not be approved.")}>Yes, let it run</button>
                <button className="desk-btn small" disabled={!!busy} onClick={() => void run(item.id, { operation: "agents", action: "mandate_state", id: item.id, state: "declined" }, "That could not be saved.")}>Not now</button>
              </div></>}
          </li>)}</ul>}
      </section>

      <section className="desk-section" aria-label="Skills everyone can use">
        <h3 className="desk-section-title">Skills everyone can use</h3>
        {!shared.length ? <p className="desk-muted">None yet. Open an employee, pick one of their skills and press “Share with everyone”, or give it to one person.</p>
          : <ul className="desk-list">{shared.map(item => <li key={item.name} className="desk-routine">
            <div className="desk-item-line">
              <div className="automations-main"><strong>{item.name}</strong><small className="desk-muted">{item.when} · {item.uses ? `used ${counted(item.uses, "time", "times")}` : "not used yet"}</small></div>
              <button className="desk-link" disabled={!!busy} onClick={() => { if (window.confirm(`Stop sharing “${item.name}”? No one on the team will have it any more.`)) void run(item.name, { operation: "agents", action: "forget_skill", agent_id: "_shared", name: item.name }, "It could not be removed."); }}>Remove</button>
            </div>
          </li>)}</ul>}
      </section>
    </div>
  </section>;
}
