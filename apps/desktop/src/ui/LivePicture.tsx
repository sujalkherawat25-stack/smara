import { useCallback, useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { keyed, pointIn, queued, type Did, type Look } from "../liveBrowser";
import "./browserPane.css";

/** The live page of one of Smara's browsers (`id`), and the owner's hands in it while they have control. */
export function useLive(id: string) {
  const [look, setLook] = useState<Look | null>(null);
  const [frame, setFrame] = useState("");
  const [problem, setProblem] = useState("");
  const picture = useRef<HTMLDivElement>(null);
  const waiting = useRef<Did[]>([]);
  const sending = useRef(false);
  const mine = !!look?.open && look.paused;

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
  return { look, setLook, frame, problem, setProblem, picture, mine, did };
}
export type Live = ReturnType<typeof useLive>;

/** The page itself: a picture to watch, or to click and type in when it is the owner's turn. */
export function LivePicture({ live }: { live: Live }) {
  const { look, frame, picture, mine, did } = live;
  return <div ref={picture} className="browser-pane-picture" data-mine={mine || undefined} tabIndex={mine ? 0 : -1} role={mine ? "application" : "img"}
    aria-label={`${look?.title || "Web page"}${mine ? ". Click or type here." : ""}`}
    onClick={event => { if (mine && event.detail === 1) did({ kind: "click", ...pointIn(event.currentTarget.getBoundingClientRect(), event.clientX, event.clientY) }); }}
    onDoubleClick={event => { if (mine) did({ kind: "click", double: true, ...pointIn(event.currentTarget.getBoundingClientRect(), event.clientX, event.clientY) }); }}
    onPaste={event => { if (mine) { event.preventDefault(); const text = event.clipboardData.getData("text/plain"); if (text) did({ kind: "text", text }); } }}
    onKeyDown={event => {
      if (!mine) return;
      const next = keyed({ key: event.key, ctrlKey: event.ctrlKey, altKey: event.altKey, metaKey: event.metaKey, shiftKey: event.shiftKey, altGraph: event.getModifierState("AltGraph") });
      if (next) { event.preventDefault(); event.stopPropagation(); did(next); }
    }}>
    {frame ? <img src={frame} alt="" draggable={false} /> : <p>Loading the picture…</p>}
  </div>;
}

/** Back, reload and the address. */
export function LiveAddress({ live }: { live: Live }) {
  const { look, mine, did } = live;
  return <div className="browser-pane-address">
    {mine && <><button type="button" aria-label="Back" title="Back" onClick={() => did({ kind: "back" })}>←</button><button type="button" aria-label="Reload" title="Reload" onClick={() => did({ kind: "reload" })}>↻</button></>}
    <span title={look?.url}>{look?.url.replace(/^https?:\/\//, "") || "New page"}</span>
  </div>;
}
