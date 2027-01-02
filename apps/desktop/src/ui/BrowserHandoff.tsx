import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { waitingBrowsers, type BrowserSessions } from "../handoff";

/** Shown above the message box while Smara's browser waits for the owner to sign in. Smara cannot press it: Smara
 * Desktop's own window is never one of the apps it may control. It looks only after a hand-over in this chat, when a
 * reply finishes and when the owner comes back to this window. */
export default function BrowserHandoff({ workspace, asked, busy, onShow }: { workspace: string; asked: number; busy: boolean; onShow?: () => void }) {
  const [waiting, setWaiting] = useState<string[]>([]);
  const [pending, setPending] = useState(false);
  const [resumed, setResumed] = useState(false);
  const [problem, setProblem] = useState("");
  const call = useCallback(async (action: "status" | "resume" | "stop", id?: string) => {
    const value = await invoke<BrowserSessions>("native_manage", { request: { operation: "browser_control", action, workspace, ...(id ? { id } : {}) } });
    const next = waitingBrowsers(value);
    setWaiting(next);
    return next;
  }, [workspace]);
  useEffect(() => { setResumed(false); setProblem(""); }, [asked, workspace]);
  useEffect(() => {
    if (!asked || !workspace) { setWaiting([]); return; }
    const look = () => { void call("status").catch(() => setWaiting([])); };
    look();
    window.addEventListener("focus", look);
    return () => window.removeEventListener("focus", look);
  }, [asked, busy, workspace, call]);
  const press = async (action: "resume" | "stop") => {
    setPending(true); setProblem("");
    try { await call(action, waiting[0]); setResumed(action === "resume"); }
    catch (reason) { setProblem(String(reason)); }
    finally { setPending(false); }
  };
  if (!waiting.length) return resumed ? <p className="browser-handoff" role="status">Smara's browser is yours to use again. Tell Smara to carry on.</p> : null;
  return <section className="browser-handoff" aria-label="Smara's browser is waiting for you">
    <span><strong>Smara's browser is waiting for you.</strong> Sign in in its window or here in the app, then press Resume. Smara never sees your password.{problem && <em role="alert"> {problem}</em>}</span>
    {onShow && <button type="button" onClick={onShow}>Show it here</button>}
    <button type="button" disabled={pending} onClick={() => void press("resume")}>I've signed in: Resume</button>
    <button type="button" className="link" disabled={pending} onClick={() => void press("stop")}>Close that browser</button>
  </section>;
}
