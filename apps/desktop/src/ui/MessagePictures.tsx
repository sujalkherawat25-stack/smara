import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import type { SentPicture } from "../nativeView";

function Picture({ picture, workspace, onOpen }: { picture: SentPicture; workspace: string; onOpen: (path: string) => void }) {
  const [source, setSource] = useState(picture.url ?? "");
  const [missing, setMissing] = useState(false);
  const name = picture.path?.split(/[\\/]/).pop() ?? "Attached picture";
  useEffect(() => {
    if (picture.url || !picture.path) { setSource(picture.url ?? ""); return; }
    let current = true;
    void invoke<{ data_url: string | null }>("native_preview_file", { workspace, path: picture.path })
      .then(preview => { if (current) { setSource(preview?.data_url ?? ""); setMissing(!preview?.data_url); } })
      .catch(() => { if (current) setMissing(true); });
    return () => { current = false; };
  }, [picture.url, picture.path, workspace]);
  if (missing || !source) return <span className="sent-picture-name">{name}</span>;
  return <button type="button" className="sent-picture" title={name} onClick={() => { if (picture.path) onOpen(picture.path); }}><img src={source} alt={name} /></button>;
}

/** The pictures under a message the owner sent. */
export function MessagePictures({ pictures, workspace, onOpen }: { pictures: SentPicture[]; workspace: string; onOpen: (path: string) => void }) {
  return <div className="sent-pictures">{pictures.map((picture, index) => <Picture key={picture.path ?? index} picture={picture} workspace={workspace} onOpen={onOpen} />)}</div>;
}
