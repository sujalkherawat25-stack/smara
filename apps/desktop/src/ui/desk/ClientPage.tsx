import { useEffect, useState } from "react";
import { activityWord, channelLine, dayLabel, initial, LOST_REASONS, messageChoices, money, planTitle, quoteDraft, STAGES, todayIso,
  type QuoteRow } from "../../deskView";
import { problemText, type Call, type ClientView, type Preview } from "./types";

const QUOTE_STATES: Record<string, string> = { draft: "Not sent", sent: "Waiting for answer", accepted: "Accepted", declined: "Declined", expired: "Expired" };
const BLANK: QuoteRow = { description: "", qty: "1", rate: "", gst: "18" };

/** One person: where they stand, what to do next, and everything that happened. Every button is the owner's own click. */
export default function ClientPage({ id, call, onBack, onClose }: { id: string; call: Call; onBack: () => void; onClose: () => void }) {
  const [client, setClient] = useState<ClientView | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState<"" | "activity" | "note" | "quote" | "lost">("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [said, setSaid] = useState("");
  const today = todayIso();

  const run = async (action: string, values: Record<string, unknown> = {}) => {
    setBusy(true); setError(""); setSaid("");
    try {
      const result = await call<{ client?: ClientView }>(action, { client: id, ...values });
      if (result.client) setClient(result.client);
      setForm("");
      return true;
    }
    catch (reason) { setError(problemText(reason)); return false; }
    finally { setBusy(false); }
  };
  useEffect(() => { setClient(null); setPreview(null); void run("client"); }, [id]);

  const write = async (template: string) => {
    setBusy(true); setError(""); setSaid("");
    try { setPreview((await call<{ preview: Preview }>("preview", { client: id, template })).preview); setForm(""); }
    catch (reason) { setError(problemText(reason)); }
    finally { setBusy(false); }
  };
  const send = async () => {
    if (!preview) return;
    setBusy(true); setError("");
    try {
      const result = await call<{ state: string; detail?: string; preview?: Preview }>("send", { client: id, template: preview.template, check: preview.check });
      if (result.state === "changed" && result.preview) { setPreview(result.preview); setError("The message changed while you were reading. Check it and send again."); return; }
      setPreview(null);
      setSaid(result.state === "sent" ? "Sent." : result.state === "handed_over" ? "Ready on WhatsApp: open the link under Recent messages." : result.detail ?? "");
      await run("client");
    }
    catch (reason) { setError(problemText(reason)); }
    finally { setBusy(false); }
  };

  if (!client) return <>
    <button className="desk-back" onClick={onBack}>‹ Back</button>
    {error ? <p className="native-error" role="alert">{error}</p> : <p className="desk-muted">Opening…</p>}
  </>;

  const lead = client.kind === "lead";
  const contact = client.contacts.find(c => !c.opted_out) ?? client.contacts[0];
  const choices = messageChoices(client, today);
  const stage = client.deal?.stage ?? client.stage;

  const show = (next: typeof form) => { setForm(next); setPreview(null); };

  return <>
    <div className="desk-row-head">
      <button className="desk-back" onClick={onBack}>‹ Back</button>
      <button className="desk-btn" onClick={onClose}>Done</button>
    </div>
    <div className="desk-person">
      <span className="desk-avatar large" aria-hidden="true">{initial(client.name)}</span>
      <div className="desk-title">
        <h2>{client.name}</h2>
        <p>{[lead ? "Lead" : "Client", client.city, contact?.phone, contact?.email, client.origin && `from ${client.origin}`].filter(Boolean).join(" · ")}</p>
        {contact?.opted_out ? <p className="desk-warn-text">Asked not to be messaged.</p> : null}
      </div>
    </div>
    {error && <p className="native-error" role="alert">{error}</p>}
    {said && <p className="desk-said" role="status">{said}</p>}

    {(lead || client.deal) && <div className="desk-card" aria-label="Where this stands">
      <div className="desk-row-head"><strong>Where it stands</strong>
        {client.chance !== null && <span className="desk-chance" title={client.why.join(", ")}>{client.chance}% likely</span>}</div>
      <div className="desk-steps" role="radiogroup" aria-label="Stage">
        {STAGES.map(([key, title]) => <button key={key} role="radio" aria-checked={stage === key} className="desk-step" data-stage={key} disabled={busy}
          onClick={() => key === "lost" ? setForm("lost") : void run("move", { stage: key })}>{title}</button>)}
      </div>
      {client.why.length > 1 && <small className="desk-muted">Why: {client.why.join(" · ")}</small>}
      {form === "lost" && <div className="desk-inline"><small className="desk-muted">Why was it lost?</small>
        <div className="desk-actions">{LOST_REASONS.map(reason => <button key={reason} className="desk-btn small" disabled={busy}
          onClick={() => void run("move", { stage: "lost", lost_reason: reason.toLowerCase() })}>{reason}</button>)}
          <button className="desk-link" onClick={() => setForm("")}>Cancel</button></div></div>}
    </div>}

    {client.plan && <div className="desk-card desk-plan">
      <div><strong>{planTitle(client.plan.plan)}</strong>
        <small className="desk-muted">Next step: {dayLabel(client.plan.next_on, today)}. It stops by itself if they reply.</small></div>
      <button className="desk-btn small" disabled={busy} onClick={() => void run("stop_plan")}>Stop</button>
    </div>}

    <div className="desk-actions" aria-label="What to do">
      {choices.slice(0, 3).map((choice, index) => <button key={choice.template} className={`desk-btn${index === 0 ? " primary" : ""}`} disabled={busy}
        onClick={() => void write(choice.template)}>{choice.label}</button>)}
      <button className="desk-btn" disabled={busy} onClick={() => show("quote")}>Make quotation</button>
      <button className="desk-btn" disabled={busy} onClick={() => show("activity")}>Add call or meeting</button>
      <button className="desk-btn" disabled={busy} onClick={() => show("note")}>Add note</button>
    </div>

    {preview && <div className="desk-card desk-new" role="dialog" aria-label="Check the message">
      <span className="desk-badge">Check before sending</span>
      <small className="desk-muted">{channelLine(preview)}{preview.channel === "email" ? ` · ${preview.subject}` : ""}</small>
      <pre className="desk-terms">{preview.text}</pre>
      {preview.attachment && <small className="desk-muted">{preview.channel === "email" ? "Attached:" : "Attach this yourself in WhatsApp:"} {preview.attachment}</small>}
      {preview.already && <small className="desk-warn-text">{preview.already}</small>}
      <div className="desk-actions">
        <button className="desk-btn primary" disabled={busy || !!preview.already} onClick={() => void send()}>Send</button>
        <button className="desk-btn" disabled={busy} onClick={() => setPreview(null)}>Cancel</button>
      </div>
    </div>}

    {form === "activity" && <ActivityForm today={today} busy={busy} onCancel={() => setForm("")} onSave={values => void run("activity", values)} />}
    {form === "note" && <NoteForm busy={busy} onCancel={() => setForm("")} onSave={text => void run("note", { text })} />}
    {form === "quote" && <QuoteForm busy={busy} onCancel={() => setForm("")} onSave={items => void run("quote", { items })} />}

    {client.open_follow_ups.length > 0 && <section className="desk-section" aria-label="To do">
      <h3 className="desk-section-title">To do</h3>
      <ul className="desk-list">{client.open_follow_ups.map(item => <li key={item.id} className="desk-item"><div className="desk-item-line">
        <div className="desk-item-main static"><strong>{item.purpose}</strong>
          <small>{activityWord(item.kind)} · {dayLabel(item.due, today)}{item.at_time ? ` at ${item.at_time}` : ""}</small></div>
        <button className="desk-btn small" disabled={busy} onClick={() => void run("done", { follow_up: item.id })}>Done</button>
      </div></li>)}</ul>
    </section>}

    {client.quotes.length > 0 && <section className="desk-section" aria-label="Quotations">
      <h3 className="desk-section-title">Quotations</h3>
      <ul className="desk-list">{client.quotes.map(quote => <li key={quote.number} className="desk-item"><div className="desk-item-line">
        <div className="desk-item-main static"><strong>{quote.number} · {money(quote.total)}</strong>
          <small>{QUOTE_STATES[quote.state] ?? quote.state} · valid until {dayLabel(quote.valid_until, today)}</small></div>
        {quote.state === "draft" && <button className="desk-btn primary small" disabled={busy} onClick={() => void write("quote_send")}>Send</button>}
        {quote.state === "sent" && <>
          <button className="desk-btn primary small" disabled={busy} onClick={() => void run("quote_answer", { number: quote.number, accepted: true })}>They said yes</button>
          <button className="desk-btn small" disabled={busy} onClick={() => void run("quote_answer", { number: quote.number, accepted: false })}>No</button></>}
      </div></li>)}</ul>
    </section>}

    {client.invoices.length > 0 && <section className="desk-section" aria-label="Bills">
      <h3 className="desk-section-title">Bills</h3>
      <ul className="desk-list">{client.invoices.map(bill => <li key={bill.number} className="desk-item"><div className="desk-item-line">
        <div className="desk-item-main static"><strong>{bill.number} · {money(bill.amount)}</strong><small>Due {dayLabel(bill.due, today)}</small></div>
        <span className="desk-state" data-state={bill.paid >= bill.amount ? "sent" : bill.due < today ? "failed" : ""}>
          {bill.paid >= bill.amount ? "Paid" : `${money(bill.amount - bill.paid)} to pay`}</span>
      </div></li>)}</ul>
    </section>}

    <section className="desk-section" aria-label="History">
      <h3 className="desk-section-title">History</h3>
      {!client.timeline.length && <p className="desk-muted">Nothing yet.</p>}
      {!!client.timeline.length && <ol className="desk-timeline">{client.timeline.map((event, index) => <li key={index} data-kind={event.kind}>
        <time>{new Date(event.at * 1000).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}</time>
        <span>{event.kind === "reply" && <b>They wrote: </b>}{event.text}</span></li>)}</ol>}
    </section>
  </>;
}

function ActivityForm({ today, busy, onSave, onCancel }: { today: string; busy: boolean; onSave: (values: Record<string, string>) => void; onCancel: () => void }) {
  const [kind, setKind] = useState("call");
  const [due, setDue] = useState(today);
  const [time, setTime] = useState("");
  const [purpose, setPurpose] = useState("");
  return <form className="desk-card desk-form" aria-label="Add a call or meeting"
    onSubmit={event => { event.preventDefault(); onSave({ kind, due, time, purpose: purpose || activityWord(kind) }); }}>
    <div className="desk-fields">
      <label>What<select value={kind} onChange={event => setKind(event.target.value)}>
        {["call", "meeting", "visit", "task", "follow_up"].map(key => <option key={key} value={key}>{activityWord(key)}</option>)}</select></label>
      <label>Day<input type="date" required value={due} onChange={event => setDue(event.target.value)} /></label>
      <label>Time<input type="time" value={time} onChange={event => setTime(event.target.value)} /></label>
    </div>
    <label>About<input value={purpose} maxLength={200} placeholder="Discuss the proposal" onChange={event => setPurpose(event.target.value)} /></label>
    <div className="desk-actions"><button className="desk-btn primary" disabled={busy}>Save</button>
      <button type="button" className="desk-btn" onClick={onCancel}>Cancel</button></div>
  </form>;
}

function NoteForm({ busy, onSave, onCancel }: { busy: boolean; onSave: (text: string) => void; onCancel: () => void }) {
  const [text, setText] = useState("");
  return <form className="desk-card desk-form" aria-label="Add a note" onSubmit={event => { event.preventDefault(); if (text.trim()) onSave(text); }}>
    <label>Note<textarea rows={3} value={text} maxLength={1500} autoFocus onChange={event => setText(event.target.value)} /></label>
    <div className="desk-actions"><button className="desk-btn primary" disabled={busy || !text.trim()}>Save</button>
      <button type="button" className="desk-btn" onClick={onCancel}>Cancel</button></div>
  </form>;
}

function QuoteForm({ busy, onSave, onCancel }: { busy: boolean; onSave: (items: unknown[]) => void; onCancel: () => void }) {
  const [rows, setRows] = useState<QuoteRow[]>([{ ...BLANK }]);
  const draft = quoteDraft(rows);
  const change = (index: number, key: keyof QuoteRow, value: string) => setRows(rows.map((row, i) => i === index ? { ...row, [key]: value } : row));
  return <form className="desk-card desk-form" aria-label="Make a quotation" onSubmit={event => { event.preventDefault(); if (!draft.problem) onSave(draft.items); }}>
    <strong>New quotation</strong>
    {rows.map((row, index) => <div className="desk-fields quote" key={index}>
      <label>Item<input value={row.description} maxLength={120} placeholder="Website design" onChange={event => change(index, "description", event.target.value)} /></label>
      <label>Qty<input value={row.qty} inputMode="decimal" onChange={event => change(index, "qty", event.target.value)} /></label>
      <label>Rate ₹<input value={row.rate} inputMode="decimal" onChange={event => change(index, "rate", event.target.value)} /></label>
      <label>GST %<input value={row.gst} inputMode="decimal" onChange={event => change(index, "gst", event.target.value)} /></label>
    </div>)}
    <button type="button" className="desk-link" onClick={() => setRows([...rows, { ...BLANK }])}>+ Add another item</button>
    <div className="desk-row-head"><span className="desk-muted">{rows.some(r => r.description || r.rate) ? draft.problem : "Nothing is sent until you press Send."}</span>
      <strong className="desk-total">{money(draft.total)}</strong></div>
    <div className="desk-actions"><button className="desk-btn primary" disabled={busy || !!draft.problem}>Save quotation</button>
      <button type="button" className="desk-btn" onClick={onCancel}>Cancel</button></div>
  </form>;
}
