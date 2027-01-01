import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import type { AgentRecord, AgentRoster } from "../agents";
import { canUseLine, ownRules, type HireCatalog } from "../hire";
type SkillDetail = { name: string; when: string; steps: number; version: number; uses: number; steps_text: string[]; checks: string[]; output: string; never: string[]; built_in?: boolean; shared?: boolean };
import { MANAGER_ID, splitJob, routinesFor, routineLine, type Routine } from "../team";
import { counted, triggerWhen, type Trigger } from "../automations";

/** An employee's job and the standing rules the owner gave them. Changing them is done by just saying so in chat. */
export default function JobPanel({ agent, onEdit, onClose, onRoster, onAutomations, team = [] }: { agent: AgentRecord; onEdit: () => void; onClose: () => void; onRoster?: (roster: AgentRoster) => void; onAutomations?: () => void; team?: AgentRecord[] }) {
  const { job, rules } = splitJob(agent.instructions);
  const manager = agent.id === MANAGER_ID;
  // Rules and tools set from here (native_hire.set_rules). Locked rules are shown but never edited.
  const [locked, setLocked] = useState<string[]>([]);
  const [caps, setCaps] = useState<HireCatalog["capabilities"]>([]);
  const [editing, setEditing] = useState(false);
  const [canUse, setCanUse] = useState<string[]>([]);
  const [ruleText, setRuleText] = useState("");
  const [saveError, setSaveError] = useState("");
  useEffect(() => {
    void invoke<{ hire: HireCatalog }>("native_manage", { request: { operation: "hire", action: "list" } })
      .then(value => { setLocked(value.hire.employees[0]?.locked_rules ?? []); setCaps(value.hire.capabilities); }).catch(() => { /* panel still shows the job */ });
  }, []);
  const startEditing = () => {
    setCanUse(agent.can_use ?? caps.map(cap => cap.id));
    setRuleText(rules.filter(rule => !locked.includes(rule)).join("\n")); setSaveError(""); setEditing(true);
  };
  const saveRules = async () => {
    try {
      const value = await invoke<{ agents?: AgentRoster }>("native_manage", { request: { operation: "hire", action: "set_rules", agent_id: agent.id, can_use: canUse, rules: ownRules(ruleText) } });
      if (value.agents) onRoster?.(value.agents);
      setEditing(false);
    } catch (reason) { setSaveError(String(reason)); }
  };
  const [routines, setRoutines] = useState<Routine[]>([]);
  const [skills, setSkills] = useState<SkillDetail[]>([]);
  const [openSkill, setOpenSkill] = useState("");
  const [skillNote, setSkillNote] = useState("");
  const [giving, setGiving] = useState("");
  const loadSkills = async (action = "skills", name = "", extra: Record<string, unknown> = {}) => {
    setSkillNote("");
    try {
      const value = await invoke<{ skills?: SkillDetail[]; task_id?: string }>("native_manage", { request: { operation: "agents", action, agent_id: agent.id, name, ...extra } });
      if (action === "run_skill") { setSkillNote(`${agent.name} started “${name}”. Follow it on the task board.`); return; }
      if (action === "share_skill") setSkillNote(extra.to === "everyone" ? `Everyone on the team can now use “${name}”.` : `${team.find(a => a.id === extra.to)?.name ?? "They"} now has “${name}” too.`);
      setSkills(value.skills ?? []);
    } catch (reason) { setSkillNote(String(reason).replace(/^Error:\s*/, "")); if (action === "skills") setSkills([]); }
  };
  const others = team.filter(member => member.id !== agent.id && member.id !== MANAGER_ID);
  useEffect(() => { void loadSkills(); }, [agent.id, agent.skills?.length]);
  const load = async (action = "status", values: Record<string, unknown> = {}) => {
    try {
      const value = await invoke<{ schedules?: Routine[] }>("native_manage", { request: { operation: "background", action, ...values } });
      setRoutines(routinesFor(value.schedules ?? [], agent.id));
    } catch { setRoutines([]); }
  };
  useEffect(() => { void load(); }, [agent.id]);
  // What starts this employee's work by itself (a new file, email or Odoo record). Changed on the Automations page.
  const [starts, setStarts] = useState<Trigger[]>([]);
  useEffect(() => {
    void invoke<{ triggers?: Trigger[] }>("native_manage", { request: { operation: "triggers", action: "list" } })
      .then(value => setStarts((value.triggers ?? []).filter(item => item.employee === agent.id && item.state !== "stopped"))).catch(() => setStarts([]));
  }, [agent.id]);
  return <section className="job-panel" aria-label={`${agent.name}'s job`}>
    <header><div><strong>{agent.name}</strong>{!manager && <small>{agent.role}</small>}</div><button className="text-button" onClick={onClose} aria-label="Close">Close</button></header>
    <h4>{manager ? "What Smara does" : "Job"}</h4>
    <p>{job || "No job written yet. Tell them in chat what they should do."}</p>
    <h4>Standing rules</h4>
    {agent.not_asking && <p className="job-not-asking">{agent.not_asking.replace("Smara won't", `${agent.name} won't`)}</p>}
    {rules.length ? <ul>{rules.map(rule => <li key={rule}>{locked.includes(rule) ? "🔒 " : ""}{rule}</li>)}</ul> : <p className="job-empty">None yet. Say “from now on …” in this chat and {agent.name} will ask to remember it.</p>}
    {!manager && <>
      <h4>Can use</h4>
      <p>{canUseLine(agent.can_use)}</p>
      {!editing && <button className="text-button" disabled={!caps.length} onClick={startEditing}>Change rules and tools</button>}
      {editing && <form className="settings-form" onSubmit={event => { event.preventDefault(); void saveRules(); }}>
        <label>Rules <small>(one per line; the 🔒 rules always stay)</small><textarea rows={4} value={ruleText} onChange={event => setRuleText(event.target.value)} /></label>
        <fieldset><legend>{agent.name} can use</legend>
          <label className="check"><input type="checkbox" checked disabled />Files and documents in your project folder</label>
          {caps.map(cap => <label className="check" key={cap.id}><input type="checkbox" checked={canUse.includes(cap.id)} onChange={() => setCanUse(current => current.includes(cap.id) ? current.filter(c => c !== cap.id) : [...current, cap.id])} />{cap.label}</label>)}
        </fieldset>
        {saveError && <small role="alert">{saveError}</small>}
        <div className="settings-actions"><button className="primary">Save</button><button type="button" onClick={() => setEditing(false)}>Cancel</button></div>
        <small>New chats and jobs of {agent.name} get only these tools. A chat that is already open keeps its old tools until you restart Smara.</small>
      </form>}
    </>}
    <h4>Skills</h4>
    {skills.length ? <ul className="job-skills">{skills.map(skill => <li key={skill.name}>
      <button className="skill-head" aria-expanded={openSkill === skill.name} onClick={() => setOpenSkill(current => current === skill.name ? "" : skill.name)}>
        <strong>{skill.name}</strong><small>{skill.when}</small>
        <span className="skill-meta">{skill.built_in ? `${skill.steps} steps · built in` : `${skill.steps} steps${skill.version > 1 ? ` · changed ${counted(skill.version - 1, "time", "times")}` : ""} · ${skill.uses ? `used ${counted(skill.uses, "time", "times")}` : "not used yet"}${skill.shared ? " · shared with everyone" : ""}`}</span>
      </button>
      {openSkill === skill.name && <div className="skill-body">
        <ol>{skill.steps_text.map((step, i) => <li key={i}>{step}</li>)}</ol>
        {!!skill.checks.length && <p><b>Checks:</b> {skill.checks.join("; ")}</p>}
        {skill.output && <p><b>Output:</b> {skill.output}</p>}
        {!!skill.never.length && <p><b>Never:</b> {skill.never.join("; ")}</p>}
        <div className="skill-actions">
          {!manager && <button className="text-button" onClick={() => void loadSkills("run_skill", skill.name)}>Run it now</button>}
          {!skill.built_in && !skill.shared && others.length > 0 && (giving === skill.name
            ? <select autoFocus aria-label={`Give “${skill.name}” to`} defaultValue="" onChange={event => { setGiving(""); if (event.target.value) void loadSkills("share_skill", skill.name, { to: event.target.value }); }} onBlur={() => setGiving("")}>
                <option value="" disabled>Give to…</option>{others.map(member => <option key={member.id} value={member.id}>{member.name}</option>)}</select>
            : <button className="text-button" onClick={() => setGiving(skill.name)}>Give to…</button>)}
          {!skill.built_in && !skill.shared && <button className="text-button" onClick={() => { if (window.confirm(`Share “${skill.name}” with everyone? Every employee can then use it, and a change to it reaches all of them.`)) void loadSkills("share_skill", skill.name, { to: "everyone" }); }}>Share with everyone</button>}
          {!skill.built_in && !skill.shared && <button className="text-button" onClick={() => { if (window.confirm(`Forget “${skill.name}”? ${agent.name} will stop doing it this way.`)) void loadSkills("forget_skill", skill.name); }}>Forget</button>}
        </div>
        {skill.built_in && <p className="job-empty">Comes with {agent.name}. To change it, tell {agent.name} in chat how you want it done.</p>}
        {skill.shared && <p className="job-empty">Shared with the whole team. Remove it on the Automations page.</p>}
      </div>}
    </li>)}</ul>
      : <p className="job-empty">None yet. Show {agent.name} how a job is done once (“this is how I want …”) and they will ask to save it as a skill.</p>}
    {skillNote && <p className="job-not-asking" role="status">{skillNote}</p>}
    <h4>Routines</h4>
    {routines.length ? <ul className="job-routines">{routines.map(item => <li key={item.id}><span>{routineLine(item)}</span>
      <button className="text-button" onClick={() => void load(item.enabled ? "pause" : "enable", { id: item.id })}>{item.enabled ? "Pause" : "Resume"}</button></li>)}</ul>
      : <p className="job-empty">None. Say “every morning at 9, check …” and {agent.name} will ask to set it up.</p>}
    {!manager && <>
      <h4>Starts when something arrives</h4>
      {starts.length ? <ul className="job-routines">{starts.map(item => <li key={item.id}><span title={item.source?.folder || undefined}>When {triggerWhen(item)}{item.state === "paused" ? " · paused" : ""}</span></li>)}</ul>
        : <p className="job-empty">None. A new file, email or Odoo record can start {agent.name}'s work by itself.</p>}
      {onAutomations && <button className="text-button" onClick={onAutomations}>Open Automations</button>}
    </>}
    <p className="job-hint">{manager
      ? "Ask Smara to hire someone, rename itself, or hand a job to an employee. Team changes ask you first, unless you chose Full auto."
      : `To change ${agent.name}'s job, tell ${agent.name} or Smara in chat. You confirm each change, unless you chose Full auto.`}</p>
    <button onClick={onEdit}>Edit by hand</button>
  </section>;
}
