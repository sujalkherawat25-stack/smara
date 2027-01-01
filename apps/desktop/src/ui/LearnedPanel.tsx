import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { skillStory } from "../learning";
import "./learning.css";

export type Learned = { agent_id: string; agent_name: string; name: string; when: string; steps: string[]; version: number; uses: number; successes: number; updated?: number | null };

/** What Smara has learned from you, in plain words, with a button to forget any of it. Learning only ever happens after your OK. */
export default function LearnedPanel({ onClose }: { onClose: () => void }) {
  const [items, setItems] = useState<Learned[] | null>(null);
  const [error, setError] = useState("");
  const ask = (action: string, values: Record<string, unknown> = {}) => invoke<{ learned?: Learned[] }>("native_manage", { request: { operation: "agents", action, ...values } });
  const load = async () => { try { setItems((await ask("skills_learned")).learned ?? []); setError(""); } catch { setError("Smara could not read what it has learned. Try again in a moment."); } };
  useEffect(() => { void load(); }, []);
  const forget = async (item: Learned) => {
    if (!window.confirm(`Forget “${item.name}”? ${item.agent_name} will stop doing it this way. You can teach it again any time.`)) return;
    try { await ask("forget_skill", { agent_id: item.agent_id, name: item.name }); await load(); } catch { setError("That could not be forgotten. Try again in a moment."); }
  };
  return <section className="learned-panel" aria-label="What Smara has learned">
    <header className="task-board-head"><div><h2>What Smara has learned</h2></div><button onClick={onClose}>Back to chat</button></header>
    <p>When you show Smara how you like a job done, it can save the steps so the next time is faster. It asks before saving one, unless you chose Full auto, and you can make it forget anything here.</p>
    {error && <p className="native-error" role="alert">{error}</p>}
    {items && !items.length && <p>Nothing yet. After Smara finishes a job with many steps, tap <b>Save how I did this</b> under its answer, and it will show up here.</p>}
    <ul className="learned-list">{(items ?? []).map(item => <li key={`${item.agent_id}/${item.name}`}>
      <div className="learned-head"><strong>{item.name}</strong><small>Learned by {item.agent_name}</small></div>
      <small>Used when: {item.when}</small>
      <small>{skillStory(item)}</small>
      <details><summary>See the {item.steps.length} steps</summary><ol>{item.steps.map((step, i) => <li key={i}>{step}</li>)}</ol></details>
      <div><button className="text-button" onClick={() => void forget(item)}>Forget this</button></div>
    </li>)}</ul>
  </section>;
}
