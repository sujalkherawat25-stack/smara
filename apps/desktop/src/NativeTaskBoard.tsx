import { useEffect, useRef, useState } from "react";
import { goalLabel, goalRequest, type Goal, type GoalList } from "./goalApi";
import { liveLine } from "./automations";
import { plainDetail } from "./taskChatView";
import "./ui/automations.css";
import type { AgentRoster } from "./agents";
import { supportsApproval } from "./nativeView";
import { commandWarning, uploadWarning, askView, changedFiles, filesText } from "./askCard";
import { approvalText, byColumn, canDismiss, canKeepGoing, canPause, canResume, canStop, inputLine, title, type Column } from "./taskBoardView";

type Props = {
  projects: { workspace: string; label: string }[]; workspace: string; profile: string; roster: AgentRoster; locked: boolean;
  onOpen: (goal: Goal) => void; onClose: () => void;
};

const SECTIONS: { id: string; label: string; columns: Column[] }[] = [
  { id: "needs_you", label: "Needs you", columns: ["needs_you"] },
  { id: "working", label: "Working", columns: ["working", "queued"] },
  { id: "stopped", label: "Paused", columns: ["stopped"] },
  { id: "done", label: "Finished", columns: ["done"] },
];
const DONE_SHOWN = 5;

/** Every background task in one short list: what needs you first. Opening a task shows it as a chat. */
/** A tool request in the same plain words as the chat's card ("Let Smara click Download in the browser?"), not the engine's raw question. */
function boardAsk(request: { method: string; params: Record<string, unknown> }): string {
  if (request.method === "item/fileChange/requestApproval") return filesText(changedFiles(request.params.smara_files)) || approvalText(request);
  if (request.method !== "mcpServer/elicitation/request") return approvalText(request);
  const view = askView(request);
  return [view.title, view.summary !== view.title ? view.summary : ""].filter(Boolean).join("\n").slice(0, 400) || approvalText(request);
}

export default function NativeTaskBoard({ projects, workspace, profile, roster, locked, onOpen, onClose }: Props) {
  const [list, setList] = useState<GoalList>({ goals: [], service: {} });
  const [details, setDetails] = useState<Record<string, Goal>>({});
  const [allDone, setAllDone] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ objective: "", criteria: "", agent: roster.default, project: workspace, edit: false, apps: false });
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const receipt = useRef(crypto.randomUUID().replaceAll("-", ""));

  const refresh = async () => {
    const result = await goalRequest<GoalList>("list");
    setList(result);
    // Approvals and the recent steps come with the full record; fetch it only for the tasks that are working or waiting.
    const wanted = result.goals.filter(goal => goal.state === "awaiting_approval" || goal.state === "running");
    const fetched = await Promise.all(wanted.map(goal => goalRequest<Goal>("get", { id: goal.id }).catch(() => null)));
    setDetails(Object.fromEntries(fetched.filter((goal): goal is Goal => !!goal).map(goal => [goal.id, goal])));
  };
  useEffect(() => {
    let disposed = false, polling = false;
    const poll = async () => {
      if (disposed || polling || (typeof document !== "undefined" && document.visibilityState === "hidden")) return;
      polling = true;
      try { await refresh(); } catch (reason) { if (!disposed) setError(String(reason)); } finally { polling = false; }
    };
    void poll();
    const timer = setInterval(() => void poll(), 2500);
    return () => { disposed = true; clearInterval(timer); };
  }, []);

  const act = async (action: string, values: Record<string, unknown> = {}) => {
    if (pending) return false;
    setPending(true); setError("");
    try { await goalRequest(action, values); await refresh(); return true; }
    catch (reason) { setError(String(reason)); return false; }
    finally { setPending(false); }
  };
  const create = async () => {
    const ok = await act("create", {
      identity: receipt.current, objective: form.objective, success_criteria: form.criteria || "The owner reviews the result",
      workspace: form.project, profile_id: profile, sandbox: form.edit ? "workspace-write" : "read-only",
      agent_id: form.agent, use_apps: form.apps, task_kind: "general",
    });
    if (ok) { receipt.current = crypto.randomUUID().replaceAll("-", ""); setCreating(false); setForm(current => ({ ...current, objective: "", criteria: "" })); }
  };
  const agentOf = (goal: Goal) => roster.roster.find(agent => agent.id === goal.spec.agent_id);
  const columns = byColumn(list.goals.map(goal => details[goal.id] ? { ...goal, approvals: details[goal.id].approvals, events: details[goal.id].events } : goal));
  const limit = list.parallel_limit ?? 4;

  const card = (goal: Goal) => {
    const agent = agentOf(goal);
    const full = details[goal.id];
    const working = goal.state === "running" || goal.state === "awaiting_approval";
    const live = working ? liveLine(goal, Date.now() / 1000, full?.approvals?.[0] ? (uploadWarning(full.approvals[0]) || commandWarning(full.approvals[0]) || boardAsk(full.approvals[0])) : "") : null;
    const line = canKeepGoing(goal) ? "Not finished yet. It saved what it found and can carry on." : working ? "" : plainDetail(goal.detail);
    return <article key={goal.id} className="task-card" data-live={live?.tone}>
      <button type="button" className="task-open" onClick={() => onOpen(goal)} title="Open this task as a chat">
        <strong>{title(goal)}</strong>
        <small>{agent ? agent.name : "Smara"} · {goalLabel(goal.state)}{line ? ` · ${line}` : ""}</small>
      </button>
      {live && live.now && <div className="task-live" data-tone={live.tone} aria-live="polite">
        <span className="task-live-dot" aria-hidden="true" />
        <span className="task-live-now">{live.now}</span>
        {live.since && <small title="When it last moved">{live.tone === "quiet" ? `no new step since ${live.since}` : live.since}</small>}
        {!!live.earlier.length && <ul className="task-live-earlier" aria-label="Earlier steps">{live.earlier.map(step => <li key={step}>{step}</li>)}</ul>}
      </div>}
      <div className="task-actions">
        {canKeepGoing(goal) && <button className="primary" disabled={pending} onClick={() => void act("keep_going", { id: goal.id })}>Keep going</button>}
        {goal.state === "ready_for_review" && <button className="primary" disabled={pending} onClick={() => void act("accept", { id: goal.id })}>Accept result</button>}
        {canResume(goal) && <button disabled={pending} onClick={() => void act("resume", { id: goal.id })}>Resume</button>}
        {canPause(goal) && <button className="link" disabled={pending} onClick={() => void act("pause", { id: goal.id })}>Pause</button>}
        {canStop(goal) && <button className="link" disabled={pending} onClick={() => { if (window.confirm("Stop this task? Its work so far is kept, but it will not continue.")) void act("stop", { id: goal.id }); }}>Stop</button>}
        {canDismiss(goal) && <button className="link" disabled={pending} onClick={() => void act("dismiss", { id: goal.id })}>Remove</button>}
      </div>
      {full?.approvals?.map(request => <div key={request.id} className="task-approval">
        <p style={{ whiteSpace: "pre-line" }}>{uploadWarning(request) || commandWarning(request) || boardAsk(request)}</p>
        {commandWarning(request) && <details><summary>Show the command</summary><pre>{String(request.params.command ?? "")}</pre></details>}
        <button className="primary" disabled={pending || !supportsApproval(request.method, request.params)} onClick={() => void act("respond", { id: goal.id, request_id: request.id, allow: true })}>Approve</button>
        <button disabled={pending || !supportsApproval(request.method, request.params)} onClick={() => void act("respond", { id: goal.id, request_id: request.id, allow: false })}>Deny</button>
      </div>)}
    </article>;
  };

  return <section className="task-board" aria-label="Task board">
    <header className="task-board-head">
      <h2>Tasks</h2>
      <div className="task-head-actions">
        <button className="primary" disabled={locked || pending || !profile || !projects.length} onClick={() => { setCreating(!creating); setError(""); }}>{creating ? "Cancel" : "New task"}</button>
        <button onClick={onClose}>Back to chat</button>
      </div>
    </header>
    {error && <p className="native-error" role="alert">{error}</p>}
    {creating && <form className="settings-form task-new" onSubmit={event => { event.preventDefault(); void create(); }}>
      <label>What should be done?<textarea required value={form.objective} onChange={event => setForm({ ...form, objective: event.target.value })} placeholder="For example: Download the GSTR-2B for October from the GST portal and compare it with the purchase register" /></label>
      <label>How will you know it is done? (optional)<textarea value={form.criteria} onChange={event => setForm({ ...form, criteria: event.target.value })} placeholder="For example: a sheet listing every invoice that does not match, with totals" /></label>
      <div className="form-pair">
        <label>Agent<select value={form.agent} onChange={event => setForm({ ...form, agent: event.target.value })}>{roster.roster.map(agent => <option key={agent.id} value={agent.id}>{agent.icon} {agent.name} · {agent.role}</option>)}</select></label>
        <label>Project<select value={form.project} onChange={event => setForm({ ...form, project: event.target.value })}>{projects.map(project => <option key={project.workspace} value={project.workspace}>{project.label}</option>)}</select></label>
      </div>
      <label className="native-tools-choice"><input type="checkbox" checked={form.edit} onChange={event => setForm({ ...form, edit: event.target.checked })} /> May create and change files in this project (it then works alone in the project)</label>
      <label className="native-tools-choice"><input type="checkbox" checked={form.apps} onChange={event => setForm({ ...form, apps: event.target.checked })} /> May use my apps (Tally, Excel…) while app control is allowed in Settings. The Smara bar shows when it acts.</label>
      <button className="primary" disabled={pending || locked || !form.objective.trim()}>Give this task</button>
      <small>Send, pay, submit, delete and similar steps still wait for your approval here.</small>
    </form>}

    <div className="task-list">
      {SECTIONS.map(section => {
        const all = section.columns.flatMap(column => columns[column]);
        if (!all.length) return null;
        const shown = section.id === "done" && !allDone ? all.slice(0, DONE_SHOWN) : all;
        return <div key={section.id} className={`task-section ${section.id}`}>
          <h3>{section.label} <small>{all.length}</small></h3>
          {shown.map(card)}
          {shown.length < all.length && <button className="link" onClick={() => setAllDone(true)}>Show all {all.length}</button>}
        </div>;
      })}
      {!list.goals.length && <p className="task-empty">No tasks yet. Ask Smara to do something that takes a while, or press New task.</p>}
    </div>

    <footer className="task-board-bar">
      <span>{list.service.running ? "Background work is on" : "Background work is off"}</span>
      <button className="link" disabled={pending} onClick={() => void act(list.service.running ? "stop_service" : "start_service")}>{list.service.running ? "Stop all background work" : "Start background work"}</button>
      <label>At once
        <select aria-label="Tasks at once" disabled={pending || locked} value={list.max_parallel ?? 2} onChange={event => void act("set_parallel", { max_parallel: Number(event.target.value) })}>
          {Array.from({ length: limit }, (_, n) => n + 1).map(n => <option key={n} value={n}>{n}</option>)}
        </select>
      </label>
      <small>{inputLine(list.input)}</small>
    </footer>
  </section>;
}
