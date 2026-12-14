import { useEffect, useRef, useState } from "react";
import { goalRequest, type Goal, type GoalList } from "../goalApi";
import { planProgress } from "../planView";
import NativeMarkdown from "../NativeMarkdown";
import "./learning.css";

const MARK: Record<string, string> = { done: "✓", working: "…", waiting: "·", needs: "!", problem: "!", stopped: "–" };

/**
 * One job split into parts, shown where the plan was made: each part in plain words, one Stop for the whole job,
 * and the single combined answer once every part is done. Parts that need the owner say so; nothing is hidden.
 */
export default function PlanProgress({ planId, onShowApprovals, onPreviewFile }: { planId: string; onShowApprovals: () => void; onPreviewFile: (path: string) => void }) {
  const [goals, setGoals] = useState<Goal[]>([]);
  const [full, setFull] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const settled = useRef(false);
  const progress = planProgress(goals, planId);

  const load = async () => {
    const list = await goalRequest<GoalList>("list");
    setGoals(list.goals);
  };
  useEffect(() => {
    let disposed = false, polling = false;
    const poll = async () => {
      if (disposed || polling || settled.current || (typeof document !== "undefined" && document.visibilityState === "hidden")) return;
      polling = true;
      try { await load(); setError(""); } catch { if (!disposed) setError("Smara cannot read this job's progress right now."); } finally { polling = false; }
    };
    void poll();
    const timer = setInterval(() => void poll(), 2500);
    return () => { disposed = true; clearInterval(timer); };
  }, [planId]);
  useEffect(() => { settled.current = !!progress && !progress.open && (progress.finished || progress.stopped); }, [progress?.finished, progress?.stopped, progress?.open]);
  // The combined answer can be long; read it whole once it exists (the list only carries the start).
  useEffect(() => {
    if (!progress?.answerId || full) return;
    void goalRequest<Goal>("get", { id: progress.answerId }).then(goal => setFull(String(goal.checkpoint?.summary ?? ""))).catch(() => undefined);
  }, [progress?.answerId]);

  const act = async (action: string, values: Record<string, unknown>) => {
    if (busy) return;
    setBusy(true); setError("");
    try { await goalRequest(action, values); settled.current = false; await load(); } catch { setError("That did not work. Try again in a moment."); } finally { setBusy(false); }
  };
  if (!progress) return <section className="plan-card" aria-label="Job progress"><p className="plan-wait">{error || "Getting the parts ready…"}</p></section>;
  return <section className="plan-card" aria-label={`Progress: ${progress.title}`} data-state={progress.finished ? "done" : progress.needsYou ? "needs" : "working"}>
    <header><strong>{progress.title}</strong><span className="plan-headline">{progress.headline}</span></header>
    <div className="plan-bar" aria-hidden="true"><i style={{ width: `${Math.round(100 * progress.done / progress.total)}%` }} /></div>
    <ol className="plan-parts">{progress.parts.map(part => <li key={part.id} data-tone={part.tone}>
      <span className="plan-mark" aria-hidden="true">{MARK[part.tone]}</span>
      <span className="plan-title">{part.title}</span><small>{part.words}</small>
      {part.canRetry && <button className="text-button" disabled={busy} onClick={() => void act("resume", { id: part.id })}>Try again</button>}
    </li>)}</ol>
    {progress.parts.some(part => part.tone === "needs") && <p className="plan-note">A part is waiting for your OK. <button className="text-button" onClick={onShowApprovals}>Open approvals</button></p>}
    {error && <p className="plan-note" role="alert">{error}</p>}
    {progress.open && <div className="plan-actions"><button disabled={busy} onClick={() => { if (window.confirm("Stop this whole job? Work already done is kept.")) void act("stop_plan", { plan: planId }); }}>Stop everything</button></div>}
    {progress.finished && (full || progress.answer) && <div className="plan-answer"><h4>Your answer</h4><NativeMarkdown text={full || progress.answer} onPreviewFile={onPreviewFile} /></div>}
  </section>;
}
