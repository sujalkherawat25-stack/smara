import { memo } from "react";
import NativeMarkdown from "./NativeMarkdown";
import { ReadAloud } from "./NativeVoice";
import { ToolCard } from "./ui/ToolCard";
import type { ViewItem } from "./nativeView";
import { sameTranscriptRow } from "./transcriptWindow";
import { MessagePictures } from "./ui/MessagePictures";
import PlanProgress from "./ui/PlanProgress";
import { usingSkillLine } from "./learning";

type Props = {
  item: ViewItem;
  busy: boolean;
  copied: boolean;
  onCopy: (item: ViewItem) => void;
  onEdit: (text: string) => void;
  onPreviewFile: (path: string) => void;
  /** Opens the list of things waiting for the owner (a part of a split job can be waiting). */
  onShowApprovals?: () => void;
  /** The project folder, for showing the pictures sent with a message. */
  workspace?: string;
  /** The agent's avatar letter and colour, shown beside its replies. */
  agentInitial?: string;
  agentTone?: string;
  /** The voice Read aloud uses: the agent's own (Smara a woman's voice, each employee theirs). */
  agentVoice?: string;
};

/**
 * Your messages sit on the right in a bubble sized to the text. Replies sit on the left beside the agent's avatar,
 * in a quiet bubble. Tool steps are not messages; they render as their own rows.
 */
function TranscriptItemView({ item, busy, copied, onCopy, onEdit, onPreviewFile, onShowApprovals = () => undefined, workspace = "", agentInitial = "S", agentTone = "teal", agentVoice }: Props) {
  if (item.kind === "separator") return <div className="history-separator" role="separator"><span>{item.text}</span></div>;
  if (item.plan && item.kind === "mcpToolCall") return <><ToolCard item={item} /><PlanProgress planId={item.plan} onShowApprovals={onShowApprovals} onPreviewFile={onPreviewFile} /></>;
  if (item.kind !== "assistant" && item.kind !== "user") return <ToolCard item={item} />;
  const reply = item.kind === "assistant";
  return (
    <article className={`native-item ${item.kind}`}>
      {reply && <span className="avatar message-avatar" data-tone={agentTone} aria-hidden="true">{agentInitial}</span>}
      <div className="message-main">
        <div className="item-heading"><div>
          {reply && <ReadAloud text={item.text} disabled={busy} voice={agentVoice} />}
          <button className="text-button" title={reply ? "Copy response" : "Copy your message"} aria-label={reply ? "Copy response" : "Copy your message"} onClick={() => onCopy(item)}>{copied ? "Copied" : reply ? "Copy response" : "Copy"}</button>
          {!reply && !busy && <button className="text-button" title="Load this text into the composer; sending creates a new follow-up" onClick={() => onEdit(item.text)}>Edit</button>}
        </div></div>
        {!reply && !!item.skill && <div className="skill-chip">{usingSkillLine(item.skill)}</div>}
        {!!item.pictures?.length && <MessagePictures pictures={item.pictures} workspace={workspace} onOpen={onPreviewFile} />}
        {reply ? <div className="message-bubble"><NativeMarkdown text={item.text} onPreviewFile={onPreviewFile} /></div> : item.text ? <pre>{item.text}</pre> : null}
      </div>
    </article>
  );
}

/** A streaming delta re-renders only the row whose object changed; the others are reused (see sameTranscriptRow). */
export const TranscriptItem = memo(TranscriptItemView, sameTranscriptRow);
