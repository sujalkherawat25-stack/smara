import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import NativeBrowser from "../NativeBrowser";
import "./browserPane.css";
import type { BrowserSessions } from "../handoff";
import { liveBrowsers } from "../liveBrowser";
import { LiveAddress, LivePicture, useLive } from "./LivePicture";

/** Smara's own browser, live beside the chat. The owner watches, and can take control to sign in, type a code or finish a step:
 * Smara is paused until they give it back. The picture stays on this PC and is not sent to the AI. */
export default function BrowserPane({ workspace, locked, onClose }: { workspace: string; locked: boolean; onClose: () => void }) {
  const [browsers, setBrowsers] = useState<string[]>([]);
  const [chosen, setChosen] = useState("");
  const [pending, setPending] = useState(false);
  const id = browsers.includes(chosen) ? chosen : browsers[browsers.length - 1] ?? "";
  const live = useLive(id);
  const { look, setLook, problem, setProblem, picture, mine } = live;

  useEffect(() => {
    let alive = true;
    const find = () => { void invoke<BrowserSessions>("native_manage", { request: { operation: "browser_control", action: "status", workspace } })
      .then(value => { if (alive) setBrowsers(current => { const next = liveBrowsers(value); return next.join() === current.join() ? current : next; }); }).catch(() => undefined); };
    find();
    const timer = setInterval(find, 2000);
    return () => { alive = false; clearInterval(timer); };
  }, [workspace]);

  const hand = async (what: "take" | "give_back") => {
    setPending(true); setProblem("");
    try {
      const { paused } = await invoke<{ paused: boolean }>("browser_live", { id, request: { do: what } });
      setLook(current => current && { ...current, paused });
      if (paused) picture.current?.focus();
    } catch (reason) { setProblem(String(reason)); }
    finally { setPending(false); }
  };

  return <aside className="browser-pane" aria-label="Smara's browser">
    <header>
      <strong>Smara's browser</strong>
      {browsers.length > 1 && <select className="chip" aria-label="Which browser" value={id} onChange={event => setChosen(event.target.value)}>{browsers.map((item, index) => <option key={item} value={item}>Browser {index + 1}</option>)}</select>}
      <span className="browser-pane-space" />
      {look?.open && (mine
        ? <button type="button" className="primary" disabled={pending} onClick={() => void hand("give_back")}>Give back to Smara</button>
        : <button type="button" disabled={pending} onClick={() => void hand("take")}>Take control</button>)}
      <button type="button" className="icon-button" aria-label="Close the browser pane" title="Close" onClick={onClose}>×</button>
    </header>
    {look?.open ? <>
      <LiveAddress live={live} />
      <p className="browser-pane-who" data-mine={mine || undefined} role="status">{mine ? "You have control. Smara waits and is not told what you type. Sign in or finish the step, then give it back." : "You are watching Smara. Take control to click or type yourself."}</p>
      {problem && <p role="alert" className="native-error">{problem}</p>}
      <LivePicture live={live} />
    </> : <p className="browser-pane-empty">No page is open. When Smara opens one in its own browser, you see it here.</p>}
    <details className="browser-pane-helper"><summary>Your own browser and its helper</summary><NativeBrowser locked={locked} /></details>
  </aside>;
}
