import { useEffect, useRef, useState } from "react";
import { goalLabel, goalRequest, type Goal } from "./goalApi";
import { supportsApproval, type NativeTurn, type ViewItem } from "./nativeView";
import { canKeepGoing, canPause, canResume, canStop, keepGoingText } from "./taskBoardView";
import { ago, askedWords, plainDetail, plainReport, taskEnded, taskSteps } from "./taskChatView";
import { isFiller } from "./automations";
import { groupTranscript } from "./toolCards";
import { TranscriptItem } from "./TranscriptItem";
import { ToolGroup } from "./ui/ToolCard";
import NativeAskCard from "./NativeAskCard";
import NativeOutcome from "./NativeOutcome";

type Props = {
  goalId: string;
  agentName: string; agentInitial: string; agentTone: string; agentVoice?: string;
  workspace: string;
  serviceRunning: boolean;
  /** Bumped by the chat when the owner sends guidance, so it shows at once. */
  revision: number;
  /** Reads the task's saved conversation; absent while the engine is not connected. */
  readTurns?: (threadId: string) => Promise<NativeTurn[]>;
  onStartService: () => void;
  onChanged: () => void;
  onPreviewFile: (path: string) => void;
};

/** A background task shown the way a chat is: the request, each step as it happens, approvals in place, then the answer. */
export default function TaskChat({ goalId, agentName, agentInitial, agentTone, agentVoice, workspace, serviceRunning, revision, readTurns, onStartService, onChanged, onPreviewFile }: Props) {
  const [goal, setGoal] = useState<Goal | null>(null);
  const [steps, setSteps] = useState<ViewItem[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [allAsked, setAllAsked] = useState(false);
  const [change, setChange] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now() / 1000);
  const read = useRef(readTurns);
  read.current = readTurns;
  const stamp = useRef("");
  const end = useRef<HTMLDivElement>(null);
  const opened = useRef("");

  const refresh = async () => {
    const next = await goalRequest<Goal>("get", { id: goalId });
    setGoal(next);
    setNow(Date.now() / 1000);
    const mark = `${next.session_id}|${next.updated}|${next.state}`;
    if (next.session_id && read.current && mark !== stamp.current) {
      stamp.current = mark;
      try { setSteps(taskSteps(await read.current(next.session_id))); }
      catch { stamp.current = ""; }          // not saved yet: the activity lines below stand in, and the next look tries again
    }
  };

  // The task loads after the chat has settled, so it brings itself into view: on opening, then only if already near the end.
  useEffect(() => {
    const pane = end.current?.closest(".native-transcript") as HTMLElement | null | undefined;
    if (!pane) return;
    const down = () => { pane.scrollTop = pane.scrollHeight; };
    const first = opened.current !== goalId;
    if (first || pane.scrollHeight - pane.scrollTop - pane.clientHeight < 400) requestAnimationFrame(down);
    if (first) window.setTimeout(down, 800);       // once more, after the chat above it and any waiting card have taken their space
    opened.current = goalId;
  }, [goal?.id, goal?.state, steps.length]);
  useEffect(() => { setGoal(null); setSteps([]); setError(""); setChange(null); stamp.current = ""; }, [goalId]);
  useEffect(() => {
    let disposed = false, busy = false, timer: number | undefined;
    const poll = async () => {
      if (disposed || busy) return;
      busy = true;
      let done = false;
      try {
        if (typeof document === "undefined" || document.visibilityState !== "hidden") await refresh();
      } catch { /* the board shows service problems; the next look tries again */ }
      finally {
        busy = false;
        done = disposed;
        if (!done) timer = window.setTimeout(() => void poll(), 2500);
      }
    };
    void poll();
    return () => { disposed = true; if (timer !== undefined) window.clearTimeout(timer); };
  }, [goalId, revision, !!readTurns]);

  const act = async (action: string, values: Record<string, unknown> = {}) => {
    if (pending) return false;
    setPending(true); setError("");
    try { await goalRequest(action, { id: goalId, ...values }); stamp.current = ""; await refresh(); onChanged(); return true; }
    catch (reason) { setError(String(reason)); return false; }
    finally { setPending(false); }
  };

  if (!goal || goal.id !== goalId) return null;
  const asked = askedWords(goal);
  const long = asked.length > 260;
  const events = goal.events ?? [];
  const guidance = events.filter(event => event.kind === "feedback");
  // Before the conversation can be read, the worker's own activity lines say what it is doing.
  // Lines like "Checking the result" only mean something while they are the current step; the bar shows that one.
  const activity: ViewItem[] = steps.length ? [] : events.filter(event => event.kind === "activity" && event.body.summary && !isFiller(event.body.summary))
    .filter((event, index, all) => index === 0 || all[index - 1].body.summary !== event.body.summary).slice(-6)
    .map(event => ({ id: `activity-${event.seq}`, kind: "separator", text: event.body.summary ?? "" }));
  const report = plainReport(goal.checkpoint?.summary);
  const showReport = !!report && ["ready_for_review", "completed", "blocked"].includes(goal.state);
  const working = goal.state === "running" || goal.state === "queued";
  const row = (item: ViewItem) => <TranscriptItem item={item} busy={working} copied={false} onCopy={copy} onEdit={ignore} onPreviewFile={onPreviewFile} workspace={workspace} agentInitial={agentInitial} agentTone={agentTone} agentVoice={agentVoice} />;

  return <section className="task-chat" aria-label={`${agentName}'s task`}>
    <article className="native-item user">
      <div className="message-main">
        {goal.spec.from_phone && <span className="task-chat-from">From your phone</span>}
        <pre>{long && !allAsked ? `${asked.slice(0, 240).trimEnd()}…` : asked}</pre>
        {long && <button type="button" className="text-button" onClick={() => setAllAsked(value => !value)}>{allAsked ? "Show less" : "Show all"}</button>}
      </div>
    </article>
    {activity.map(item => <div key={item.id} className="task-chat-note">{item.text}</div>)}
    {groupTranscript(steps).map(segment => segment.type === "item"
      ? <div key={segment.item.id}>{row(segment.item)}</div>
      : <ToolGroup key={segment.key} items={segment.items} running={segment.running && working}>{row}</ToolGroup>)}
    {guidance.map(event => <article key={event.seq} className="native-item user"><div className="message-main"><pre>{event.body.summary}</pre></div></article>)}
    {showReport && row({ id: `report-${goal.id}`, kind: "assistant", text: report })}
    <NativeOutcome goal={goal} onPreviewFile={onPreviewFile} />
    {goal.approvals?.map(request => <NativeAskCard key={request.id} request={request} waiting={1} relevant agentName={agentName}
      onDecide={allow => void act("respond", { request_id: request.id, allow: allow && supportsApproval(request.method, request.params) })}
      onAnswer={given => void act("respond", { request_id: request.id, answers: Object.fromEntries(Object.entries(given).map(([key, value]) => [key, { answers: [value] }])) })} />)}
    {canKeepGoing(goal) && <p className="task-chat-note" style={{ whiteSpace: "pre-line" }}>{keepGoingText(goal)}</p>}
    {error && <p className="native-error" role="alert">{error}</p>}
    {change !== null && <form className="task-chat-change" onSubmit={event => { event.preventDefault(); const text = change.trim(); if (text) void act("feedback", { text }).then(sent => { if (sent) setChange(null); }); }}>
      <input aria-label="What should change" placeholder="What should change?" autoFocus value={change} onChange={event => setChange(event.target.value)} />
      <button type="submit" className="primary" disabled={pending || !change.trim()}>Send to task</button>
    </form>}
    <div className="task-chat-bar" data-state={goal.state}>
      <span className="task-chat-dot" aria-hidden="true" />
      <span role="status">{goalLabel(goal.state)}{!taskEnded(goal) && goal.detail ? ` · ${plainDetail(goal.detail)}` : ""}{goal.updated ? ` · ${ago(now - goal.updated)}` : ""}</span>
      <span className="task-chat-actions">
        {!taskEnded(goal) && !serviceRunning && <button type="button" className="text-button" disabled={pending} onClick={onStartService}>Start background work</button>}
        {canKeepGoing(goal) && <button type="button" className="primary" disabled={pending} onClick={() => void act("keep_going")}>Keep going</button>}
        {goal.state === "ready_for_review" && <button type="button" className="primary" disabled={pending} onClick={() => void act("accept")}>Accept result</button>}
        {["ready_for_review", "paused", "blocked"].includes(goal.state) && <button type="button" className="text-button" disabled={pending} onClick={() => setChange(value => value === null ? "" : null)}>{goal.state === "ready_for_review" ? "Ask for changes" : "Add a note"}</button>}
        {canResume(goal) && <button type="button" className="text-button" disabled={pending} onClick={() => void act("resume")}>Resume</button>}
        {canPause(goal) && <button type="button" className="text-button" disabled={pending} onClick={() => void act("pause")}>Pause</button>}
        {canStop(goal) && <button type="button" className="text-button" disabled={pending} onClick={() => { if (window.confirm("Stop this task? Its work so far is kept, but it will not continue.")) void act("stop"); }}>Stop</button>}
      </span>
    </div>
    <div ref={end} />
  </section>;
}

const copy = (item: ViewItem) => { void navigator.clipboard?.writeText(item.text); };
const ignore = () => undefined;
