import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import type { AgentRoster } from "../agents";
import { EMPTY_CATALOG, canUseLine, choiceProblem, defaultChoice, hireRequest, listState, ownRules, shown, teamKey, type HireCatalog, type HireChoice, type HireEntry } from "../hire";

const manage = <T,>(request: Record<string, unknown>) => invoke<T>("native_manage", { request: { operation: "hire", ...request } });

/** The last list and the team it was fetched for: fetching starts a program, so reopening the page should not wait for it. */
let last: { team: string; catalog: HireCatalog } | null = null;

/**
 * The Hire page: ready-made employees, each with a written job, rules that keep the owner in charge, and only the tools
 * the job needs. Hiring one adds them to the team; their first job can be sent from their chat.
 */
export default function HirePanel({ roster, locked, onHired, onRoster, onCustom, onOpen, onClose }: {
  roster: AgentRoster; locked: boolean; onHired: (agentId: string, firstJob: string) => void; onRoster: (roster: AgentRoster) => void;
  onCustom: () => void; onOpen: (agentId: string) => void; onClose: () => void;
}) {
  const [catalog, setCatalog] = useState<HireCatalog>(() => last?.team === teamKey(roster.roster) ? last.catalog : EMPTY_CATALOG);
  const [department, setDepartment] = useState("");
  const [open, setOpen] = useState<HireEntry | null>(null);
  const [choice, setChoice] = useState<HireChoice | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const team = teamKey(roster.roster);
  const load = async () => {
    setError("");
    try { const value = await manage<{ hire: HireCatalog }>({ action: "list" }); last = { team, catalog: value.hire }; if (alive.current) setCatalog(value.hire); }
    catch (reason) { if (alive.current) setError(String(reason)); }
  };
  useEffect(() => { void load(); }, [team]);
  const pick = (entry: HireEntry) => { setOpen(entry); setChoice(defaultChoice(entry)); setError(""); };
  const taken = roster.roster.map(agent => agent.name);
  const waiting = listState(catalog, error);
  const problem = choice ? choiceProblem(choice, taken) : "";
  const hire = async () => {
    if (!open || !choice || problem) return;
    setBusy(true); setError("");
    try {
      const value = await manage<{ agents?: AgentRoster }>(hireRequest(open, choice));
      if (value.agents) {
        onRoster(value.agents);
        const member = value.agents.roster.find(agent => agent.template === open.id);
        if (member) onHired(member.id, open.first_jobs[0] ?? "");
      }
      setOpen(null); setChoice(null);
    } catch (reason) { if (alive.current) setError(String(reason)); } finally { if (alive.current) setBusy(false); }
  };
  const toggle = (list: string[], item: string) => list.includes(item) ? list.filter(value => value !== item) : [...list, item];

  return <section className="hosted-panel hire-panel" aria-label="Hire an employee">
    <header className="task-board-head"><div><h2>Hire an employee</h2><p>Each one comes with a job, rules that keep you in charge, and only the tools the job needs. Nothing is sent, paid or deleted without your OK.</p></div><button className="text-button" onClick={onClose}>Close</button></header>
    {error && <p role="alert" className="native-error">{error}</p>}
    {!open && waiting === "loading" && <p role="status" className="hire-waiting">Loading employees…</p>}
    {!open && waiting === "failed" && <button className="text-button" onClick={() => void load()}>Try again</button>}
    {!open && !waiting && <>
      <div className="hire-departments" role="tablist" aria-label="Departments">
        <button role="tab" aria-selected={department === ""} onClick={() => setDepartment("")}>All</button>
        {catalog.departments.filter(d => catalog.employees.some(e => e.department === d.id)).map(d => <button role="tab" key={d.id} aria-selected={department === d.id} onClick={() => setDepartment(d.id)}>{d.label}</button>)}
      </div>
      <ul className="hire-grid">
        {shown(catalog, department).map(entry => <li key={entry.id} className="hire-card" data-on-team={entry.on_team}>
          <div className="hire-card-head"><span className="hire-icon" aria-hidden="true">{entry.icon}</span><div><strong>{entry.on_team ? entry.member_name : entry.name}</strong><small>{entry.role}</small></div></div>
          <p>{entry.pitch}</p>
          {entry.tested.length > 0 && <small className="hire-tested">Checked on {entry.tested.length} {entry.tested.length === 1 ? "job" : "jobs"} in Smara's business test</small>}
          <div className="hire-card-actions">
            {entry.on_team ? <><span className="hire-badge">On your team</span><button className="text-button" onClick={() => onOpen(entry.member_id)}>Open chat</button></>
              : <button className="primary" onClick={() => pick(entry)}>See job</button>}
          </div>
        </li>)}
      </ul>
      <p className="hire-custom">Need someone else? <button className="text-button" onClick={onCustom}>Describe the job to Smara</button> and Smara sets them up with the same safe rules.</p>
    </>}
    {open && choice && <div className="hire-detail">
      <button className="text-button" onClick={() => { setOpen(null); setChoice(null); }}>← All employees</button>
      <div className="hire-card-head"><span className="hire-icon" aria-hidden="true">{open.icon}</span><div><strong>{open.name}</strong><small>{open.role}</small></div></div>
      <p>{open.pitch}</p>
      <h4>What they do</h4><ul>{open.duties.map(item => <li key={item}>{item}</li>)}</ul>
      <h4>What they need from you</h4><ul>{open.needs.map(item => <li key={item}>{item}</li>)}</ul>
      {open.tested.length > 0 && <p className="hire-tested">Checked with the real model on made-up shop data: {open.tested_jobs?.join("; ") || `${open.tested.length} jobs`}.</p>}
      <form className="settings-form" onSubmit={event => { event.preventDefault(); void hire(); }}>
        <label>Name<input value={choice.name} maxLength={40} onChange={event => setChoice({ ...choice, name: event.target.value })} /></label>
        <fieldset><legend>Always (cannot be switched off)</legend>
          <ul className="hire-locked">{open.locked_rules.map(rule => <li key={rule}><span aria-hidden="true">🔒</span> {rule}</li>)}</ul>
        </fieldset>
        {open.rules.length > 0 && <fieldset><legend>Good habits for this job</legend>
          {open.rules.map(rule => <label className="check" key={rule}><input type="checkbox" checked={choice.keep.includes(rule)} onChange={() => setChoice({ ...choice, keep: toggle(choice.keep, rule) })} />{rule}</label>)}
        </fieldset>}
        <label>Your own rules <small>(one per line, optional)</small><textarea rows={3} value={choice.own} placeholder={"Reply in Hindi to customers from Jaipur\nCC me on anything above ₹50,000"} onChange={event => setChoice({ ...choice, own: event.target.value })} /></label>
        <fieldset><legend>What {choice.name.trim() || open.name} can use</legend>
          <label className="check"><input type="checkbox" checked disabled />Files and documents in your project folder</label>
          {catalog.capabilities.map(cap => <label className="check" key={cap.id}><input type="checkbox" checked={choice.canUse.includes(cap.id)} onChange={() => setChoice({ ...choice, canUse: toggle(choice.canUse, cap.id) })} />{cap.label}{open.can_use.includes(cap.id) ? "" : " (not needed for this job)"}</label>)}
          <small>{canUseLine(choice.canUse)}. They do not get the tools left out here, and cannot pass such work to someone else. Everyone can still search the web, and run commands on this PC under your project's rules.</small>
        </fieldset>
        {ownRules(choice.own).length > 0 && <small>{ownRules(choice.own).length} rule(s) of your own will be added.</small>}
        {problem && <small role="alert">{problem}</small>}
        {locked && !busy && <small role="status">Smara is working in the open chat. You can hire once it finishes or you answer its question.</small>}
        <div className="settings-actions"><button className="primary" disabled={busy || locked || !!problem}>Hire {choice.name.trim() || open.name}</button></div>
      </form>
    </div>}
  </section>;
}
