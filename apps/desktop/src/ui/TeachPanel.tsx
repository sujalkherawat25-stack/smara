import { useCallback, useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import type { AgentRecord } from "../agents";
import { STAGES, clock, linesOf, normalizeUrl, saveProblem, skillOf, stageOf, startProblem, tryDetails, type TeachDraft, type TeachState } from "../teach";
import { LiveAddress, LivePicture, useLive } from "./LivePicture";
import "./teach.css";

const call = (action: string, values: Record<string, unknown> = {}) =>
  invoke<TeachState>("native_manage", { request: { operation: "teach", action, ...values } });
const words = (reason: unknown) => String(reason).replace(/^Error: /, "");
const IDLE: TeachState = { state: "idle", detail: "", start_url: "", steps: [], count: 0 };

/** Teach a task: the owner says what they want, shows it once in the browser, checks the write-up, and lets the employee try it.
 * Saving is the owner's own press on a draft they can read and change; nothing is learned before it. */
export default function TeachPanel({ employees, current = "", profile = "", locked, onChat, onBoard, onClose }: { employees: AgentRecord[]; current?: string; profile?: string; locked: boolean;
  onChat: (agentId: string, text: string) => void; onBoard: () => void; onClose: () => void }) {
  const [state, setState] = useState<TeachState>(IDLE);
  const [employee, setEmployee] = useState(employees.some(agent => agent.id === current) ? current : employees[0]?.id ?? "");
  const [goal, setGoal] = useState("");
  const [url, setUrl] = useState("");
  const [ownWindow, setOwnWindow] = useState(false);
  const [note, setNote] = useState("");
  const [draft, setDraft] = useState<TeachDraft | null>(null);
  const [saved, setSaved] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [tried, setTried] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const alive = useRef(true);
  const live = useLive(state.state === "recording" ? state.view ?? "" : "");
  const person = employees.find(agent => agent.id === employee);
  const who = person?.name ?? "them";
  const stage = stageOf(state, !!saved);
  const recorded = state.steps.filter(step => step.kind !== "note").length;
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { if (!employee && employees[0]) setEmployee(employees[0].id); }, [employees, employee]);

  const take = useCallback((next: TeachState) => { if (alive.current) { setState(next); if (next.draft) setDraft(now => now ?? next.draft!); } }, []);
  const act = useCallback(async (what: string, work: () => Promise<TeachState>) => {
    setBusy(what); setError("");
    try { const next = await work(); take(next); return next; }
    catch (reason) { if (alive.current) setError(words(reason)); return null; }
    finally { if (alive.current) setBusy(""); }
  }, [take]);
  const writeUp = useCallback(async () => { setDraft(null); await act("draft", () => call("draft", { profile })); }, [act, profile]);

  const wasRecording = useRef(false);
  useEffect(() => { void act("", () => call("status")); }, [act]);
  useEffect(() => {
    if (state.state === "recording") {
      wasRecording.current = true;
      const timer = window.setInterval(() => { void call("status").then(take).catch(() => undefined); }, 1500);
      return () => window.clearInterval(timer);
    }
    // Done, the ten minutes, or the window was closed: the write-up follows by itself.
    if (wasRecording.current && state.state === "stopped") { wasRecording.current = false; if (recorded) void writeUp(); }
  }, [state.state, recorded, take, writeUp]);

  const problem = startProblem(url, employee) || (goal.trim() ? "" : "Say what the result should be.");
  const startOver = async () => { setSaved(""); setDraft(null); setValues({}); setTried(false); await act("discard", () => call("discard")); };
  const change = (part: Partial<TeachDraft>) => setDraft(now => now && { ...now, ...part });
  const save = async () => {
    if (!draft) return;
    const next = await act("save", () => call("save", { agent_id: employee, skill: skillOf(draft), replaces: saved }));
    if (next?.saved && alive.current) setSaved(next.saved.name);
  };
  const tryIt = async () => {
    if (!draft) return;
    setBusy("try"); setError("");
    try { await invoke("native_manage", { request: { operation: "agents", action: "run_skill", agent_id: employee, name: saved, details: tryDetails(draft.inputs, values) } }); if (alive.current) setTried(true); }
    catch (reason) { if (alive.current) setError(words(reason)); }
    finally { if (alive.current) setBusy(""); }
  };
  const [editing, setEditing] = useState(false);
  const checking = stage === "check" || editing;

  return <section className="hosted-panel teach-panel" aria-label="Teach a task">
    <header className="task-board-head"><div><h2>Teach a task</h2><p>Show a browser job once. {person ? person.name : "An employee"} does it the same way next time.</p></div><button className="text-button" onClick={onClose}>Close</button></header>
    <ol className="teach-stages" aria-label="Steps">{STAGES.map(item => <li key={item.id} aria-current={item.id === stage ? "step" : undefined} data-done={STAGES.findIndex(x => x.id === item.id) < STAGES.findIndex(x => x.id === stage) || undefined}>{item.label}</li>)}</ol>
    {error && <p role="alert" className="native-error">{error}</p>}
    {state.state === "failed" && <p role="alert" className="native-error">{state.detail || "Could not record."}</p>}
    {employees.length === 0 ? <p className="inbox-empty">Hire an employee first, then teach them.</p> : <>

      {stage === "say" && <form className="settings-form teach-form" onSubmit={event => { event.preventDefault(); if (!problem) void act("start", () => call("start", { url: normalizeUrl(url), goal, window: ownWindow })); }}>
        {state.state === "stopped" && <p role="status">Nothing was recorded. Try again and click through the job.</p>}
        <label>Who learns it<select value={employee} onChange={event => setEmployee(event.target.value)}>{employees.map(agent => <option key={agent.id} value={agent.id}>{agent.name} · {agent.role}</option>)}</select></label>
        <label>What should the result be?<textarea rows={2} maxLength={400} value={goal} placeholder="Download last month's unpaid orders and give me the total" onChange={event => setGoal(event.target.value)} /></label>
        <label>Website where it starts<input value={url} autoComplete="off" placeholder="example.com/orders" onChange={event => setUrl(event.target.value)} /></label>
        <label className="teach-tick"><input type="checkbox" checked={ownWindow} onChange={event => setOwnWindow(event.target.checked)} /><span>Use a separate browser window <small>Choose this if the site does not open here, or the job uploads a file.</small></span></label>
        <div className="settings-actions"><button className="primary" disabled={!!busy || locked || !!problem} title={problem}>{busy === "start" ? "Opening…" : "Start recording"}</button></div>
        <small>Up to 10 minutes. What you click and type on that site is written down on this PC; passwords, codes and card details are never kept. Afterwards the steps go to your AI model to be written up.</small>
      </form>}

      {stage === "show" && <div className="teach-show">
        <div className="teach-bar"><span className="teach-dot" aria-hidden="true" /><strong role="timer">{clock(state.seconds ?? 0)}</strong><span>of {clock(state.limit ?? 600)}</span>
          <span className="teach-goal" title={state.goal}>{state.goal}</span>
          <button type="button" disabled={!!busy} onClick={() => void startOver()}>Cancel</button>
          <button type="button" className="primary" disabled={!!busy} onClick={() => void act("stop", () => call("stop"))}>{busy === "stop" ? "Finishing…" : "Done"}</button></div>
        <div className="teach-stage">
          <div className="teach-page">{state.view
            ? <><LiveAddress live={live} />{live.problem && <p role="alert" className="native-error">{live.problem}</p>}<LivePicture live={live} /></>
            : <p className="teach-away">{state.detail.startsWith("Opening") ? "Opening the browser…" : "Do the job in the window that opened, then press Done here."}</p>}</div>
          <div className="teach-side">
            <form onSubmit={event => { event.preventDefault(); const text = note.trim(); if (text) void act("note", () => call("note", { text })).then(next => { if (next) setNote(""); }); }}>
              <label>Add a note<textarea rows={2} maxLength={300} value={note} placeholder="Why, or a rule: only orders above 10,000" onChange={event => setNote(event.target.value)} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} /></label>
              <button disabled={!note.trim() || !!busy}>Add</button></form>
            <strong>Written down so far</strong>
            <ol className="teach-steps" aria-label="Recorded steps">{state.steps.slice(-12).map(step => <li key={step.n} value={step.n + 1} data-note={step.kind === "note" || undefined}>{step.text}</li>)}</ol>
          </div></div>
      </div>}

      {checking && (busy === "draft" ? <p role="status" className="teach-writing"><span className="thinking-text">Writing up what you showed…</span></p>
        : !draft ? <div className="settings-actions"><button className="primary" disabled={!!busy} onClick={() => void writeUp()}>Write it up</button><button disabled={!!busy} onClick={() => void startOver()}>Start over</button></div>
        : <form className="settings-form teach-form" onSubmit={event => { event.preventDefault(); if (!saveProblem(draft)) void save().then(() => setEditing(false)); }}>
          <p role="status">{draft.by === "steps" ? "No AI model could be reached, so these are your own clicks, word for word. Change them so they work with other data." : "This is a draft. Read it and change anything that is not how you do it."}</p>
          <div className="teach-two"><label>Name<input value={draft.name} maxLength={80} onChange={event => change({ name: event.target.value })} /></label>
            <label>Who learns it<select value={employee} disabled={!!saved} onChange={event => setEmployee(event.target.value)}>{employees.map(agent => <option key={agent.id} value={agent.id}>{agent.name} · {agent.role}</option>)}</select></label></div>
          <label>When to use it<textarea rows={2} maxLength={400} value={draft.when_to_use} onChange={event => change({ when_to_use: event.target.value })} /></label>
          <fieldset><legend>What changes each time</legend>
            {draft.inputs.map((item, index) => <div className="teach-row" key={index}><input aria-label={`What changes ${index + 1}`} value={item.name} maxLength={80} onChange={event => change({ inputs: draft.inputs.map((old, at) => at === index ? { ...old, name: event.target.value } : old) })} />
              <input aria-label={`Example ${index + 1}`} placeholder="Example" value={item.example} maxLength={120} onChange={event => change({ inputs: draft.inputs.map((old, at) => at === index ? { ...old, example: event.target.value } : old) })} />
              <button type="button" aria-label={`Remove what changes ${index + 1}`} onClick={() => change({ inputs: draft.inputs.filter((_, at) => at !== index) })}>×</button></div>)}
            {draft.inputs.length < 12 && <button type="button" className="text-button" onClick={() => change({ inputs: [...draft.inputs, { name: "", example: "" }] })}>Add</button>}</fieldset>
          <fieldset><legend>Steps</legend>
            {draft.steps.map((step, index) => <div className="teach-row" key={index}><span aria-hidden="true">{index + 1}</span><textarea aria-label={`Step ${index + 1}`} rows={Math.min(4, 1 + Math.floor(step.length / 80))} maxLength={600} value={step} onChange={event => change({ steps: draft.steps.map((old, at) => at === index ? event.target.value : old) })} />
              <button type="button" aria-label={`Remove step ${index + 1}`} onClick={() => change({ steps: draft.steps.filter((_, at) => at !== index) })}>×</button></div>)}
            {draft.steps.length < 40 && <button type="button" className="text-button" onClick={() => change({ steps: [...draft.steps, ""] })}>Add a step</button>}</fieldset>
          <label><span>Stop and tell me unless <small>(one on each line)</small></span><Lines value={draft.checks} onChange={checks => change({ checks })} /></label>
          <label><span>Never do this <small>(one on each line)</small></span><Lines value={draft.never} placeholder="Send anything before I have seen it" onChange={never => change({ never })} /></label>
          <label>What to give me at the end<textarea rows={2} maxLength={800} value={draft.output} onChange={event => change({ output: event.target.value })} /></label>
          {!saved && <details className="teach-shown"><summary>What you showed ({state.steps.length})</summary>
            <ol className="teach-steps">{state.steps.map(step => <li key={step.n} data-note={step.kind === "note" || undefined}><span>{step.text}</span><button type="button" className="text-button" aria-label={`Remove recorded step ${step.n + 1}`} disabled={!!busy} onClick={() => void act("remove", () => call("remove", { step: step.n }))}>Remove</button></li>)}</ol>
            <button type="button" disabled={!!busy || !recorded} onClick={() => void writeUp()}>Write it up again</button></details>}
          <div className="settings-actions"><button className="primary" disabled={!!busy || locked || !!saveProblem(draft)} title={saveProblem(draft)}>{busy === "save" ? "Saving…" : saved ? "Save changes" : `Teach ${who} this`}</button>
            {saved ? <button type="button" onClick={() => setEditing(false)}>Back</button> : <button type="button" disabled={!!busy} onClick={() => void startOver()}>Start over</button>}</div>
        </form>)}

      {stage === "try" && !editing && draft && <div className="settings-form teach-form">
        <p role="status"><strong>{who} learned “{saved}”.</strong> Try it once with other data before you rely on it.</p>
        {draft.inputs.filter(item => item.name.trim()).map(item => <label key={item.name}>{item.name}<input value={values[item.name] ?? item.example} onChange={event => setValues(now => ({ ...now, [item.name]: event.target.value }))} /></label>)}
        {tried && <p role="status">{who} is on it. Follow it on the task board; if a step goes wrong, change the steps here and try again.</p>}
        <div className="settings-actions"><button className={tried ? "" : "primary"} disabled={!!busy || locked} onClick={() => void tryIt()}>{busy === "try" ? "Starting…" : tried ? "Try again" : "Try it now"}</button>
          {tried && <button className="primary" onClick={onBoard}>Open the task board</button>}
          <button onClick={() => setEditing(true)}>Change the steps</button>
          <button onClick={() => void startOver()}>Teach another</button></div>
        <small>A try-out is real work on the real site. {who} stops and asks before anything that sends, pays, deletes or submits.</small>
      </div>}
    </>}
  </section>;
}

/** A list shown as one line each, kept as typed while the owner is still writing. */
function Lines({ value, placeholder, onChange }: { value: string[]; placeholder?: string; onChange: (lines: string[]) => void }) {
  const [text, setText] = useState(value.join("\n"));
  return <textarea rows={Math.max(2, Math.min(6, value.length + 1))} placeholder={placeholder} value={text} onChange={event => { setText(event.target.value); onChange(linesOf(event.target.value)); }} />;
}
