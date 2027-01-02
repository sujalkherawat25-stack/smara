import { useCallback, useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import NativeBrowser from "../NativeBrowser";
import "./browserPane.css";
import type { BrowserSessions } from "../handoff";
import { keyed, liveBrowsers, pointIn, queued, type Did, type Look } from "../liveBrowser";

/** Smara's own browser, live beside the chat. The owner watches, and can take control to sign in, type a code or finish a step:
 * Smara is paused until they give it back. The picture stays on this PC and is not sent to the AI. */
export default function BrowserPane({ workspace, locked, onClose }: { workspace: string; locked: boolean; onClose: () => void }) {
  const [browsers, setBrowsers] = useState<string[]>([]);
  const [chosen, setChosen] = useState("");
  const [look, setLook] = useState<Look | null>(null);
  const [frame, setFrame] = useState("");
  const [problem, setProblem] = useState("");
  const [pending, setPending] = useState(false);
  const picture = useRef<HTMLDivElement>(null);
  const waiting = useRef<Did[]>([]);
  const sending = useRef(false);
  const id = browsers.includes(chosen) ? chosen : browsers[browsers.length - 1] ?? "";
  const mine = !!look?.open && look.paused;

  useEffect(() => {
    let alive = true;
    const find = () => { void invoke<BrowserSessions>("native_manage", { request: { operation: "browser_control", action: "status", workspace } })
      .then(value => { if (alive) setBrowsers(current => { const next = liveBrowsers(value); return next.join() === current.join() ? current : next; }); }).catch(() => undefined); };
    find();
    const timer = setInterval(find, 2000);
    return () => { alive = false; clearInterval(timer); };
  }, [workspace]);

  useEffect(() => {
    setLook(null); setFrame(""); setProblem(""); waiting.current = [];
    if (!id) return;
    let alive = true;
    void (async () => {
      let since = 0;
      while (alive) {
        try {
          if (document.hidden) { await new Promise(done => setTimeout(done, 1000)); continue; }
          const next = await invoke<Look>("browser_live", { id, request: { do: "look", since } });
          if (!alive) return;
          since = next.seq;
          const { frame: image, ...rest } = next;
          setLook(rest);
          if (image) setFrame("data:image/jpeg;base64," + image);
          await new Promise(done => setTimeout(done, next.open ? 60 : 1000));
        } catch { if (alive) { setLook(null); setFrame(""); } await new Promise(done => setTimeout(done, 1500)); since = 0; }
      }
    })();
    return () => { alive = false; };
  }, [id]);

  const send = useCallback(async () => {
    if (sending.current) return;
    sending.current = true;
    try {
      while (waiting.current.length) {
        const events = waiting.current.slice(0, 50);
        waiting.current = waiting.current.slice(50);
        await invoke("browser_live", { id, request: { do: "input", events } });
        setProblem("");
      }
    } catch (reason) { waiting.current = []; setProblem(String(reason)); }
    finally { sending.current = false; }
  }, [id]);
  const did = useCallback((event: Did) => { waiting.current = queued(waiting.current, event); void send(); }, [send]);

  // React's own wheel listener cannot stop the pane from scrolling under the page.
  useEffect(() => {
    const box = picture.current;
    if (!box || !mine) return;
    const wheel = (event: WheelEvent) => { event.preventDefault(); did({ kind: "wheel", ...pointIn(box.getBoundingClientRect(), event.clientX, event.clientY), dy: event.deltaY }); };
    box.addEventListener("wheel", wheel, { passive: false });
    return () => box.removeEventListener("wheel", wheel);
  }, [mine, did, !!frame]);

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
      <div className="browser-pane-address">
        {mine && <><button type="button" aria-label="Back" title="Back" onClick={() => did({ kind: "back" })}>←</button><button type="button" aria-label="Reload" title="Reload" onClick={() => did({ kind: "reload" })}>↻</button></>}
        <span title={look.url}>{look.url.replace(/^https?:\/\//, "") || "New page"}</span>
      </div>
      <p className="browser-pane-who" data-mine={mine || undefined} role="status">{mine ? "You have control. Smara waits and is not told what you type. Sign in or finish the step, then give it back." : "You are watching Smara. Take control to click or type yourself."}</p>
      {problem && <p role="alert" className="native-error">{problem}</p>}
      <div ref={picture} className="browser-pane-picture" data-mine={mine || undefined} tabIndex={mine ? 0 : -1} role={mine ? "application" : "img"}
        aria-label={`${look.title || "Web page"}${mine ? ". Click or type here." : ""}`}
        onClick={event => { if (mine && event.detail === 1) did({ kind: "click", ...pointIn(event.currentTarget.getBoundingClientRect(), event.clientX, event.clientY) }); }}
        onDoubleClick={event => { if (mine) did({ kind: "click", double: true, ...pointIn(event.currentTarget.getBoundingClientRect(), event.clientX, event.clientY) }); }}
        onPaste={event => { if (mine) { event.preventDefault(); const text = event.clipboardData.getData("text/plain"); if (text) did({ kind: "text", text }); } }}
        onKeyDown={event => {
          if (!mine) return;
          const next = keyed({ key: event.key, ctrlKey: event.ctrlKey, altKey: event.altKey, metaKey: event.metaKey, shiftKey: event.shiftKey, altGraph: event.getModifierState("AltGraph") });
          if (next) { event.preventDefault(); event.stopPropagation(); did(next); }
        }}>
        {frame ? <img src={frame} alt="" draggable={false} /> : <p>Loading the picture…</p>}
      </div>
    </> : <p className="browser-pane-empty">No page is open. When Smara opens one in its own browser, you see it here.</p>}
    <details className="browser-pane-helper"><summary>Your own browser and its helper</summary><NativeBrowser locked={locked} /></details>
  </aside>;
}
