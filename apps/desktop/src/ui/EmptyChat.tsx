import { useState } from "react";
import type { AgentRecord } from "../agents";
import { GALLERY, roleOrDefault } from "../gallery";
import "./learning.css";

/** Starter prompts per built-in employee. Each one fills the composer; the owner still reviews and sends it. Smara itself has the gallery. */
const STARTERS: Record<string, string[]> = {
  kiran: ["Who owes me the most this month?", "Summarise the totals in my Tally export", "Check this sheet for duplicate invoices", "Make an Excel sheet of this month's totals"],
  rohan: ["Draft a polite reminder for overdue dues", "Which customers are more than 30 days late?", "What is due this week?"],
  scout: ["Find the public price of a product on a shop's site", "List the contact details on a public business page"],
  kavya: ["Make a 30-second reel for my Diwali offer", "Make an emotional story reel about my shop", "Make a short how-to video from these screenshots",
    "Which voices can you use for Hindi?"],
  linkedin: ["Learn how I write on LinkedIn from my past posts", "Plan and write my LinkedIn posts for next week", "Review how my last posts did and what to do next", "Improve my LinkedIn profile"],
  meera: ["Learn how I write on Instagram from my past posts", "Plan a week of Instagram posts for my business", "Write a caption and hashtags for this product photo", "Give me five reel ideas for my shop"],
  aarav: ["Check my email and tell me what needs a reply today", "Draft a polite follow-up to a customer who has not replied", "Draft a WhatsApp message announcing my new offer"],
  nisha: ["Make a one-page poster as a PDF and a picture for WhatsApp", "Make a Word report from this sheet", "Make a short PowerPoint from these figures", "Read the attached PDF and list the key figures"],
};
const GENERAL = ["What can you help me with?", "Read the file I attach and tell me what it says"];
const ROLE_KEY = "smara.gallery.role";

type Props = {
  agent: AgentRecord | undefined;
  projectLabel: string;
  hasModel: boolean;
  /** A model is saved but none is picked yet (only possible with two or more saved models). */
  modelsSaved?: boolean;
  connecting: boolean;
  onPick: (text: string) => void;
};

/** The first thing in an empty chat: who you are talking to, and what to ask them. */
export function EmptyChat({ agent, projectLabel, hasModel, modelsSaved, connecting, onPick }: Props) {
  const ready = hasModel && !connecting;
  const gallery = ready && (!agent || agent.id === "smara");
  const [role, setRole] = useState(() => { try { return roleOrDefault(window.localStorage.getItem(ROLE_KEY)); } catch { return roleOrDefault(null); } });
  const choose = (id: string) => { setRole(id); try { window.localStorage.setItem(ROLE_KEY, id); } catch { /* the choice is only a convenience */ } };
  const starters = ready && !gallery ? (agent && STARTERS[agent.id]) || GENERAL : [];
  const jobs = GALLERY.find(item => item.id === role)?.jobs ?? [];
  return (
    <div className="empty-chat">
      <h1>{agent && agent.id !== "smara" ? `What should ${agent.name} work on?` : "What should we work on?"}</h1>
      <div className="empty-role">{agent?.role && agent.id !== "smara" ? `${agent.role} · ${projectLabel}` : projectLabel}</div>
      {!hasModel && <p className="empty-hint">{modelsSaved ? "Pick your model in the box next to the message field to get started." : "Sign in to Smara, or add your own AI service, in Settings > Models to get started."}</p>}
      {hasModel && connecting && <p className="empty-hint">Getting things ready…</p>}
      {gallery && <>
        <p className="empty-hint">Pick the kind of work you do, then tap a job to start. You can change the words before you send.</p>
        <div className="gallery-roles" role="group" aria-label="Kind of work">
          {GALLERY.map(item => <button key={item.id} aria-pressed={item.id === role} onClick={() => choose(item.id)}>{item.label}</button>)}
        </div>
        <div className="starter-grid" role="list" aria-label={`Example jobs: ${GALLERY.find(item => item.id === role)?.label}`}>
          {jobs.map(text => <button key={text} className="starter" role="listitem" onClick={() => onPick(text)}>{text}</button>)}
        </div>
      </>}
      {starters.length > 0 && <div className="starter-grid" role="list" aria-label="Ideas to start with">
        {starters.map(text => <button key={text} className="starter" role="listitem" onClick={() => onPick(text)}>{text}</button>)}
      </div>}
    </div>
  );
}
