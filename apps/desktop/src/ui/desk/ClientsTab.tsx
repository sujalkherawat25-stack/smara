import { useEffect, useState } from "react";
import { initial, stageTitle } from "../../deskView";
import { problemText, type Call, type Found } from "./types";

/** Everyone in the client book, found as you type. */
export default function ClientsTab({ call, onOpen }: { call: Call; onOpen: (client: string) => void }) {
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<Found[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    const wait = window.setTimeout(() => {
      call<{ clients: Found[] }>("clients", { query })
        .then(result => { if (current) { setFound(result.clients); setError(""); } })
        .catch(reason => { if (current) setError(problemText(reason)); });
    }, query ? 250 : 0);
    return () => { current = false; window.clearTimeout(wait); };
  }, [query]);
  return <>
    <input className="desk-search" type="search" aria-label="Search clients" placeholder="Search by name, mobile, email or GSTIN" value={query}
      onChange={event => setQuery(event.target.value)} />
    {error && <p className="native-error" role="alert">{error}</p>}
    {found && !found.length && <p className="desk-muted">{query ? "No one by that name." : "No one yet. Import your list in chat, or add a lead under Pipeline."}</p>}
    {!!found?.length && <ul className="desk-list">{found.map(person => <li key={person.id} className="desk-item">
      <button className="desk-row" onClick={() => onOpen(person.id)}>
        <span className="desk-avatar small" aria-hidden="true">{initial(person.name)}</span>
        <span className="desk-item-main static"><strong>{person.name}</strong>
          <small>{[person.city, person.contact?.phone || person.contact?.email].filter(Boolean).join(" · ") || "No contact yet"}</small></span>
        <span className="desk-state">{person.kind === "lead" ? stageTitle(person.stage) : "Client"}</span>
        <span className="desk-chevron" aria-hidden="true">›</span>
      </button>
    </li>)}</ul>}
  </>;
}
