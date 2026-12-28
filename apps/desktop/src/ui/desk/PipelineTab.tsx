import { useState } from "react";
import { dayLabel, activityWord, money, STAGES, stageTitle, todayIso } from "../../deskView";
import type { Deal, Pipeline } from "./types";

/** The sales pipeline as grouped lists, one per stage: who, how much, how likely and what happens next. */
export default function PipelineTab({ pipeline, busy, onOpen, onAdd, onMerge }: {
  pipeline: Pipeline; busy: boolean; onOpen: (client: string) => void;
  onAdd: (values: Record<string, string>) => Promise<boolean>; onMerge: (keep: string, other: string, question: string) => void;
}) {
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ name: "", phone: "", email: "", source: "", note: "" });
  const today = todayIso();
  const { totals } = pipeline;
  const groups = STAGES.map(([stage, title]) => ({ stage, title, deals: pipeline.deals.filter(deal => deal.stage === stage),
    value: pipeline.stages.find(s => s.stage === stage)?.value ?? 0 })).filter(group => group.deals.length);
  const field = (key: keyof typeof form, label: string, extra: Record<string, unknown> = {}) =>
    <label>{label}<input value={form[key]} onChange={event => setForm({ ...form, [key]: event.target.value })} {...extra} /></label>;

  return <>
    <div className="desk-tiles">
      <div className="desk-tile"><strong>{totals.open}</strong><span>in progress</span></div>
      <div className="desk-tile"><strong>{money(totals.value)}</strong><span>all together</span></div>
      <div className="desk-tile"><strong>{money(totals.weighted)}</strong><span>likely to come</span></div>
      <div className="desk-tile"><strong>{totals.won_30_days.count} · {totals.lost_30_days.count}</strong><span>won · lost, 30 days</span></div>
    </div>
    <div className="desk-check">
      <button className="desk-btn primary" onClick={() => setAdding(!adding)}>+ New lead</button>
      <small>Enquiries from email land here by themselves when that is switched on.</small>
    </div>
    {adding && <form className="desk-card desk-form" aria-label="New lead" onSubmit={event => {
      event.preventDefault();
      void onAdd(form).then(done => { if (done) { setAdding(false); setForm({ name: "", phone: "", email: "", source: "", note: "" }); } });
    }}>
      <div className="desk-fields">
        {field("name", "Name", { required: true, maxLength: 120, autoFocus: true })}
        {field("phone", "Mobile", { inputMode: "tel", maxLength: 16 })}
        {field("email", "Email", { type: "email", maxLength: 120 })}
        {field("source", "Came from", { placeholder: "Referral, walk-in…", maxLength: 40 })}
      </div>
      {field("note", "What they want", { maxLength: 500 })}
      <div className="desk-actions"><button className="desk-btn primary" disabled={busy}>Add lead</button>
        <button type="button" className="desk-btn" onClick={() => setAdding(false)}>Cancel</button></div>
    </form>}

    {!groups.length && <div className="desk-card desk-empty">
      <span className="desk-empty-icon" aria-hidden="true">🌱</span>
      <h3>No enquiries in progress</h3>
      <p>Add a lead here, import your list in chat, or switch on picking up enquiries from your email.</p>
    </div>}
    {groups.map(group => <section key={group.stage} className="desk-section" aria-label={group.title}>
      <h3 className="desk-section-title">{group.title} · {group.deals.length}{group.value > 0 ? ` · ${money(group.value)}` : ""}</h3>
      <ul className="desk-list">{group.deals.map(deal => <li key={deal.client + deal.title} className="desk-item">
        <button className="desk-row" onClick={() => onOpen(deal.client)}>
          <span className="desk-item-main static"><strong>{deal.name}</strong><small data-tone={deal.stale || deal.overdue ? "warn" : undefined}>{nextLine(deal, today)}</small></span>
          {deal.value > 0 && <span className="desk-money">{money(deal.value)}</span>}
          <span className="desk-chance" title={deal.why.join(", ")}>{deal.chance}%</span>
          <span className="desk-chevron" aria-hidden="true">›</span>
        </button>
      </li>)}</ul>
    </section>)}

    {pipeline.duplicates.length > 0 && <section className="desk-section" aria-label="Possible duplicates">
      <h3 className="desk-section-title">Same person twice?</h3>
      <ul className="desk-list">{pipeline.duplicates.map(pair => <li key={pair.keep.id + pair.other.id} className="desk-item"><div className="desk-item-line">
        <div className="desk-item-main static"><strong>{pair.keep.name} and {pair.other.name}</strong><small>{pair.why}</small></div>
        <button className="desk-btn small" disabled={busy} onClick={() => onMerge(pair.keep.id, pair.other.id,
          `Merge "${pair.other.name}" into "${pair.keep.name}"? Contacts, bills and history move across. Nothing is deleted.`)}>Merge</button>
      </div></li>)}</ul>
    </section>}
  </>;
}

/** The one line under a name: what happens next, or that nothing does. */
export function nextLine(deal: Deal, today: string): string {
  if (deal.next) return `${activityWord(deal.next.kind)} · ${dayLabel(deal.next.due, today)}${deal.next.at_time ? ` ${deal.next.at_time}` : ""}`;
  if (deal.plan) return `Following up by itself · next: ${dayLabel(deal.plan.next_on, today).replace(/^(Today|Tomorrow|Yesterday)$/, word => word.toLowerCase())}`;
  if (deal.stale) return `Quiet for ${deal.quiet_days} days`;
  return `Nothing planned at "${stageTitle(deal.stage)}"`;
}
