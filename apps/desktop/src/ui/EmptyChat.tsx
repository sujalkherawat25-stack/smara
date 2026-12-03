import type { AgentRecord } from "../agents";

/** Starter prompts per built-in agent. Each one fills the composer; the owner still reviews and sends it. */
const STARTERS: Record<string, string[]> = {
  smara: ["What is my team working on?", "Make a poster for our next event", "Make this month's report as a Word file", "Check my mail and tell me what needs a reply",
    "Have Kiran total this month's sales, then Nisha write it up", "Hire someone to handle my email inbox"],
  kiran: ["Who owes me the most this month?", "Summarise the totals in my Tally export", "Check this sheet for duplicate invoices", "Make an Excel sheet of this month's totals"],
  rohan: ["Draft a polite reminder for overdue dues", "Which customers are more than 30 days late?", "What is due this week?"],
  scout: ["Find the public price of a product on a shop's site", "List the contact details on a public business page"],
  kavya: ["Make a 30-second reel for my Diwali offer", "Make an emotional story reel about my shop", "Make a short how-to video from these screenshots",
    "Which voices can you use for Hindi?"],
  nisha: ["Make a one-page poster as a PDF and a picture for WhatsApp", "Make a Word report from this sheet", "Make a short PowerPoint from these figures", "Read the attached PDF and list the key figures"],
};
const GENERAL = ["What can you help me with?", "Summarise my open dues", "Read the file I attach and tell me what it says"];

type Props = {
  agent: AgentRecord | undefined;
  projectLabel: string;
  hasModel: boolean;
  connecting: boolean;
  onPick: (text: string) => void;
};

/** The first thing in an empty chat: who you are talking to, and what to ask them. */
export function EmptyChat({ agent, projectLabel, hasModel, connecting, onPick }: Props) {
  const starters = hasModel && !connecting ? (agent && STARTERS[agent.id]) || GENERAL : [];
  return (
    <div className="empty-chat">
      <h1>{agent ? `What should ${agent.name} work on?` : "What should we work on?"}</h1>
      <div className="empty-role">{agent?.role ? `${agent.role} · ${projectLabel}` : projectLabel}</div>
      {!hasModel && <p className="empty-hint">Add a model in Settings to get started.</p>}
      {hasModel && connecting && <p className="empty-hint">Preparing your project…</p>}
      {starters.length > 0 && <div className="starter-grid" role="list" aria-label="Ideas to start with">
        {starters.map(text => <button key={text} className="starter" role="listitem" onClick={() => onPick(text)}>{text}</button>)}
      </div>}
    </div>
  );
}
