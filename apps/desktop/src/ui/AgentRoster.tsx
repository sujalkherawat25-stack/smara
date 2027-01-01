import { useState } from "react";
import { playSpeech } from "../NativeVoice";

/** What the owner types when creating or editing an agent. `voice`: the voice Talk and Read aloud use (empty: chosen for them). */
export type AgentDraft = { id?: string; name: string; role: string; icon: string; instructions: string; preset: boolean; voice?: string };

const voiceName = (voice: string) => voice.charAt(0).toUpperCase() + voice.slice(1);

type Props = {
  draft: AgentDraft;
  /** The voices that can be chosen, a woman's or a man's. */
  voices?: { female: string[]; male: string[] };
  problem: string;
  disabled: boolean;
  onChange: (patch: Partial<AgentDraft>) => void;
  onSubmit: () => void;
  onCancel: () => void;
};

/** The form to create or edit an agent. It opens as a dialog over the chat; Escape or Cancel closes it. */
export function AgentForm({ draft, voices, problem, disabled, onChange, onSubmit, onCancel }: Props) {
  const title = draft.id ? "Edit employee" : "New employee";
  const [hearing, setHearing] = useState(false), [voiceProblem, setVoiceProblem] = useState("");
  const hear = async () => {
    if (!draft.voice || hearing) return;
    setHearing(true); setVoiceProblem("");
    try { await playSpeech(`Namaste, I'm ${draft.name.trim() || "your new employee"}.`, () => true, () => undefined, draft.voice); }
    catch (reason) { setVoiceProblem(String(reason)); }
    finally { setHearing(false); }
  };
  return (
    <form className="agent-form" aria-label={title} onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); onCancel(); } }} onSubmit={event => { event.preventDefault(); onSubmit(); }}>
      <h2>{title}</h2>
      <label>Name<input autoFocus value={draft.name} maxLength={40} disabled={disabled} onChange={event => onChange({ name: event.target.value })} /></label>
      <label>Role<input value={draft.role} maxLength={60} placeholder="For example: Accounts" disabled={disabled} onChange={event => onChange({ role: event.target.value })} /></label>
      <label>Instructions<textarea rows={3} value={draft.instructions} maxLength={2000} disabled={disabled} onChange={event => onChange({ instructions: event.target.value })} /></label>
      {voices && <div className="agent-voice">
        <label>Voice<select value={draft.voice ?? ""} disabled={disabled} onChange={event => onChange({ voice: event.target.value || undefined })}>
          {!draft.voice && <option value="">Chosen for them</option>}
          <optgroup label="A woman's voice">{voices.female.map(voice => <option key={voice} value={voice}>{voiceName(voice)}</option>)}</optgroup>
          <optgroup label="A man's voice">{voices.male.map(voice => <option key={voice} value={voice}>{voiceName(voice)}</option>)}</optgroup>
        </select></label>
        <button type="button" className="text-button" disabled={!draft.voice || hearing} onClick={() => void hear()}>{hearing ? "Playing…" : "Hear it"}</button>
        {voiceProblem && <small role="alert">{voiceProblem}</small>}
      </div>}
      <small>Instructions guide this employee in new chats. They cannot change Smara's rules or what the project allows.</small>
      {problem && <p role="alert">{problem}</p>}
      <div className="agent-form-actions">
        <button type="submit" className="primary" disabled={disabled}>Save</button>
        <button type="button" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
