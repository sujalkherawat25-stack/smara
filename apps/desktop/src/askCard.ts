/** What asks the owner whatever mode they chose, said once so every card and page says the same true thing. It mirrors
 *  native_full_auto.py: in Full auto, or where the owner said "don't ask", sending and posting go ahead without a card; paying or
 *  ordering, passwords and codes, and deleting or overwriting their files still ask every time. */
export const STILL_ASKS = "Paying or ordering, passwords and codes, and deleting your files always ask you. Sending and posting ask too, unless you chose Full auto or told Smara not to ask.";

/** The team as the app last loaded it, so a card names an employee the way the owner knows them. The model passes an id or
 *  a lowercase name: on 2 Jan 2027 a trigger card read "let isha start on it?" and a routine card "Let rohan do this". */
let teamNames: { id: string; name: string }[] = [];

export function setTeamNames(list: { id?: string; name?: string }[]): void {
  teamNames = list.filter(item => item && typeof item.id === "string" && typeof item.name === "string" && item.name.trim())
    .map(item => ({ id: item.id as string, name: (item.name as string).trim() }));
}

/** "isha", "isha-518c82" or "ISHA" -> "Isha" from the team; a name not on the team is shown with a capital letter. */
export function employeeName(value: string): string {
  const raw = value.trim();
  if (!raw) return "";
  const bare = (text: string) => text.toLowerCase().replace(/-[0-9a-f]{6}$/, "");
  const found = teamNames.find(item => item.id.toLowerCase() === raw.toLowerCase())
    ?? teamNames.find(item => item.name.toLowerCase() === raw.toLowerCase())
    ?? teamNames.find(item => bare(item.id) === bare(raw));
  if (found) return found.name;
  const id = raw.replace(/-[0-9a-f]{6}$/, "");
  return id === id.toLowerCase() ? id.charAt(0).toUpperCase() + id.slice(1) : id;
}

/** Server name the runtime gives a connector: `conn_<id>`. */
export const isConnectorServer = (server: string) => /^conn_[a-z0-9_]+$/.test(server);

/** "conn_google_sheets" -> "Google sheets". Used when the connector's own label is not at hand. */
export function connectorLabel(server: string): string {
  const words = server.replace(/^conn_/, "").split("_").filter(Boolean).join(" ");
  return words ? words[0].toUpperCase() + words.slice(1) : "this service";
}

/** "mail_send" -> "mail send": a tool name read as words. */
export const toolWords = (tool: string) => tool.replace(/^mcp__conn_[a-z0-9_]+__/, "").replace(/[_-]+/g, " ").trim();

/** Plain-language wording for the approval card that takes the composer's place while Smara waits for the owner. */
export type AskView = { title: string; summary: string; detail: string; kind: "command" | "files" | "browser" | "computer" | "access" | "tool" | "team"; risky: boolean;
  /** Button words when "Allow" and "Don't allow" would not fit (a plan says Go, a skill says Save it). */
  allow?: string; deny?: string;
  /** The apps an app-access card may also allow screenshots for (sent to Gemma 4, Smara's picture model, when a button has no name). */
  pictures?: string[] };

const RISKY = /\b(send|submit|pay|payment|delete|remove|publish|post|transfer|upload|sign in|login|log in|purchase|buy|confirm)\b/i;

const TOOL_WORDS: Record<string, string> = {
  browser_navigate: "open a page", browser_click: "click", browser_type: "type into a field", browser_fill_form: "fill a form",
  browser_select_option: "choose an option", browser_press_key: "press a key", browser_file_upload: "upload a file",
  browser_tabs: "switch tabs", browser_handle_dialog: "answer a page dialog", browser_drag: "drag on the page",
};

function str(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

/** Splits "Allow the playwright tool browser_click: Download (JSON)?" into the tool and what it acts on. */
function parseToolMessage(message: string): { tool: string; target: string } | null {
  const match = /tool\s+([A-Za-z0-9_.-]+)\s*:?\s*(.*?)\??$/s.exec(message);
  return match ? { tool: match[1], target: match[2].trim() } : null;
}

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

const TEAM_TITLES: Record<string, string> = { "Hire an employee": "team_hire", "Change an employee": "team_update", "Remember a rule": "team_remember", "Set up a routine": "team_routine", "Start a job when something arrives": "team_trigger", "Share a skill": "skill_share", "Remove an employee": "team_remove", "Save a skill": "skill_save", "Forget a skill": "skill_forget", "Plan a job": "job_plan", "Approve a skill routine": "skill_routine_approve" };
function toolFromTitle(title: string): string { return TEAM_TITLES[title] ?? ""; }

/** Ready-made employees Smara can hire by `template` (native_hire.CATALOG; tests/test_native_hire.py keeps the two the same). */
export const READY_MADE: Record<string, { name: string; role: string; does: string }> = {
  priya: { name: "Priya", role: "Sales executive", does: "Cleans your lead lists, keeps the sales pipeline up to date and drafts follow-ups." },
  ravi: { name: "Ravi", role: "Customer support", does: "Sorts customer messages, drafts replies from your own policies and checks refund claims." },
  isha: { name: "Isha", role: "Stock, purchase and production", does: "Keeps your stock in Smara's own book: reorder drafts per supplier, goods received, supplier bills checked against the order, batches and expiry, production from your recipes." },
  neha: { name: "Neha", role: "Attendance and salary", does: "Turns the attendance register into a salary sheet with every deduction shown." },
  crm: { name: "Tara", role: "Client relations", does: "Picks up enquiries, follows them up until they say yes or no, sends quotations and keeps your client book, every day." },
  cadesk: { name: "Dev", role: "CA firm client desk", does: "Tracks every client's GST, TDS, ITR, advance tax and ROC dates, collects their documents and follows up on fees, every day." },
  export: { name: "Anya", role: "Export desk", does: "For freelancers and agencies paid from abroad: export invoices under your LUT, payments matched to invoices, the GSTR-1 file, the bank's EDF and your tax set-aside." },
  billing: { name: "Yash", role: "Billing and GST", does: "Makes your GST invoices, challans and credit notes in Smara's own book, chases payments, and makes the GSTR-1 file, the GSTR-3B working and the Tally import for your CA." },
  odoo: { name: "Arjun", role: "Odoo back office", does: "Works in your Odoo: quotations from leads, vendor bills from PDFs, reorder drafts, payment reminders and the GST summary. Drafts only; you confirm and post." },
};
/** What a ready-made employee may use beyond files, said on the hire card (native_hire.CATALOG can_use; tests/test_native_hire.py). */
const READY_USES: Record<string, string> = {
  odoo: "Can use your connected apps (Settings > Connectors), such as your Odoo: reading and drafts there. No browser or screen.",
};
/** Ready-made employees who keep the client book (native_hire.CLIENT_DESK). */
const CLIENT_DESK = ["crm", "cadesk"];
/** Ready-made employees who keep the business book (native_books.TEMPLATES). */
const BOOK_KEEPERS = ["isha", "billing"];

/** Team changes (hire, change, remember) in the owner's words: who, what, and the job text to check. */
function teamView(server: string, tool: string, params: Record<string, unknown>, plain = ""): AskView | null {
  if (server !== "smara_team" && tool !== "job_plan" && !tool.startsWith("team_") && !tool.startsWith("skill_")) return null;
  const who = str(params.name) || employeeName(str(params.employee));
  if (tool === "team_hire" && str(params.template)) {
    // The tool uses the ready-made job, whatever role or job the call also carries, so the card shows that one.
    const ready = READY_MADE[str(params.template).toLowerCase()];
    if (!ready) return { kind: "team", title: `Hire ${str(params.name) || "a ready-made employee"}?`, summary: `Ready-made employee "${str(params.template)}" from the Hire page.`, detail: "", risky: false };
    const desk = CLIENT_DESK.includes(str(params.template).toLowerCase())
      ? " Gets the client desk: one client book, a check every morning at 9:00 that reports to you, and messages only when you say yes or under a routine you approved."
      : str(params.template).toLowerCase() === "export"
        ? " Gets the export desk on this PC: your bank details, a payment with no bank document, matching a payment by hand and cancelling an invoice wait for your yes. Nothing is filed or sent."
        : BOOK_KEEPERS.includes(str(params.template).toLowerCase())
          ? " Gets Smara's business book on this PC: issuing an invoice, confirming an order, recording a payment, changing stock or a GST rate and cancelling wait for your yes. Nothing is sent or filed."
          : "";
    return { kind: "team", title: `Hire ${str(params.name) || ready.name} (${ready.role.toLowerCase()})?`,
      summary: `${ready.does} Works with your files, can search the web and run commands under your project's rules. ${READY_USES[str(params.template).toLowerCase()] ?? "No browser, screen or connected apps."}${desk} ${STILL_ASKS}`, detail: "", risky: false };
  }
  if (tool === "team_hire") return { kind: "team", title: `Hire ${who || "a new employee"}${str(params.role) ? ` as ${str(params.role)}` : ""}?`,
    summary: str(params.job), detail: "", risky: false };
  if (tool === "team_remember") return { kind: "team", title: `Should ${who || "this employee"} remember this from now on?`, summary: str(params.rule), detail: "", risky: false };
  if (tool === "skill_share") {
    const to = employeeName(str(params.to));
    const owner = employeeName(str(params.employee));
    const everyone = /^(everyone|all|team|the team)$/i.test(to);
    return { kind: "team", title: everyone ? `Share “${str(params.name)}” with everyone?` : `Give “${str(params.name)}” to ${to || "them"}?`,
      summary: everyone ? `Every employee can use ${owner ? `${owner}'s` : "this"} skill, and a change to it reaches all of them.` : `${to || "They"} get their own copy of ${owner ? `${owner}'s` : "the"} skill and can change it without changing ${owner ? `${owner}'s` : "the original"}.`,
      detail: "", risky: false };
  }
  if (tool.startsWith("skill_")) {
    // Skill tools name the employee by id ("kiran", "zoya-1a2b3c"); show it as a name.
    const employee = employeeName(str(params.employee));
    return skillView(tool, employee, params, plain);
  }
  if (tool === "job_plan") return planView(params);
  if (tool === "team_remove") return { kind: "team", title: `Remove ${who || "this employee"} from the team?`,
    summary: "Their past chats stay. You can hire someone again any time.", detail: "", risky: true };
  if (tool === "team_routine" && str(params.watch_for)) {
    const gap = { "15min": "15 minutes", "30min": "30 minutes", hour: "hour" }[str(params.every) as "hour"] ?? str(params.every);
    return { kind: "team", title: `Let ${who || "this employee"} watch for ${str(params.watch_for).slice(0, 80)}?`, summary: `${str(params.task)}

Checks every ${gap}.`,
      detail: `Stays quiet when nothing new matches; only a real finding reaches you. Read-only. ${STILL_ASKS}`, risky: false };
  }
  if (tool === "team_routine") {
    // "monday" or "Mon" from the model reads as "Monday"; nothing given keeps "every week".
    const day = WEEKDAYS.find(name => [name.toLowerCase(), name.slice(0, 3).toLowerCase()].includes(str(params.weekday).toLowerCase()));
    const when = { hour: "every hour", day: `every day at ${str(params.at) || "09:00"}`, week: `every ${day ?? "week"} at ${str(params.at) || "09:00"}` }[str(params.every) as "hour"] ?? str(params.every);
    return { kind: "team", title: `Let ${who || "this employee"} do this ${when}?`, summary: str(params.task),
      detail: `Each run is read-only and reports back. ${STILL_ASKS}`, risky: false };
  }
  if (tool === "team_trigger") {
    const kind = str(params.kind);
    const types = Array.isArray(params.file_types) && params.file_types.length ? params.file_types.map(t => String(t).toUpperCase()).join("/") : "";
    const what = kind === "folder" ? `a new ${types || ""} file lands in ${str(params.folder) || "the folder"}`.replace(/\s+/g, " ")
      : kind === "email" ? `a new email arrives${str(params.from) ? ` from ${str(params.from)}` : ""}${str(params.subject) ? ` about “${str(params.subject)}”` : ""}${params.attachments_only === false ? "" : " with a file"}`
      : kind === "odoo" ? `a new ${str(params.odoo_record) || "record"} appears in your Odoo` : "something new arrives";
    const look = { folder: "every few seconds", email: "every 2 minutes", odoo: "every 5 minutes" }[kind] ?? "regularly";
    const perDay = Number(params.per_day) > 0 ? Number(params.per_day) : 20;
    return { kind: "team", title: `Whenever ${what}, let ${employeeName(str(params.employee)) || "this employee"} start on it?`,
      summary: `${str(params.task)}${str(params.skill) ? `\n\nFollows the skill “${str(params.skill)}”.` : ""}`,
      detail: `Smara looks ${look} without using AI, and starts a job only when something new comes. What is there already is left alone. At most ${perDay} jobs a day. ${STILL_ASKS} Pause or stop it any time in Automations.`, risky: false };
  }
  if (tool === "team_update") {
    const changes = [str(params.name) && `name → ${str(params.name)}`, str(params.role) && `role → ${str(params.role)}`].filter(Boolean).join(", ");
    return { kind: "team", title: `Change ${str(params.employee) || "this employee"}?`, summary: [changes, str(params.job) && `New job: ${str(params.job)}`].filter(Boolean).join("\n\n"), detail: "", risky: false };
  }
  return null;
}

/** One big job split into parts, as the plan card: what each part does, what waits for what, and about how long. */
function planView(params: Record<string, unknown>): AskView {
  const parts = (Array.isArray(params.parts) ? params.parts : []).filter((part): part is Record<string, unknown> => !!part && typeof part === "object");
  const title = (id: unknown) => str(parts.find(part => str(part.id) === str(id))?.title) || str(id);
  const lines = parts.map((part, i) => {
    const after = Array.isArray(part.after) ? part.after.map(title).filter(Boolean) : [];
    return `${i + 1}. ${str(part.title) || str(part.task).slice(0, 70)}${after.length ? ` (after ${after.join(" and ")})` : ""}`;
  });
  const minutes = typeof params.minutes === "number" && params.minutes > 0 ? Math.round(params.minutes) : 0;
  const together = parts.filter(part => !(Array.isArray(part.after) && part.after.length)).length;
  return { kind: "team", title: `I'll do “${str(params.title) || "this"}” in ${parts.length} parts${minutes ? `, about ${minutes} minutes` : ""}. Go?`,
    summary: lines.join("\n"),
    detail: `${together > 1 ? `${together} parts start together. ` : ""}Parts that need another part's result wait for it. Smara puts everything into one answer at the end. `
      + `${STILL_ASKS} One Stop button ends the whole job.`,
    risky: false, allow: "Go", deny: "Not now" };
}

/** Teaching or forgetting a workflow: the owner checks the exact steps the employee will follow from now on. */
function skillView(tool: string, who: string, params: Record<string, unknown>, plain = ""): AskView | null {
  if (tool === "skill_save") {
    const steps = Array.isArray(params.steps) ? params.steps.map(String) : str(params.steps).split(/\r?\n/).filter(Boolean);
    const extra = [str(params.output) && `Output: ${str(params.output)}`,
      Array.isArray(params.never) && params.never.length ? `Never: ${params.never.map(String).join("; ")}` : "",
      str(params.change_note) && `Change: ${str(params.change_note)}`].filter(Boolean).join("\n");
    return { kind: "team", title: `Teach ${who || "this employee"} “${str(params.name) || "this workflow"}”?`,
      summary: [`Use when: ${str(params.when_to_use)}`, steps.map((step, i) => `${i + 1}. ${step}`).join("\n")].join("\n\n"),
      detail: extra, risky: false, allow: "Save it", deny: "Not now" };
  }
  if (tool === "skill_routine_approve") {
    // The card exactly as the PC made and keeps it (native_mandates), never the model's words. Without it the owner saw the
    // engine's raw "Allow the smara_team MCP server to run tool" line (1 Jan 2027 audit).
    const name = /^(.{1,40}?) can run "/.exec(plain)?.[1] || who || "your employee";
    return { kind: "team", title: `Let ${name} run “${str(params.name) || "this skill"}” by itself from now on?`,
      summary: plain || "The routine's card could not be read. Say Not now and ask to see the card again.",
      detail: "", risky: false, allow: plain ? "Yes, every time" : "Allow", deny: "Not now" };
  }
  if (tool === "skill_forget") return { kind: "team", title: `Should ${who || "this employee"} forget “${str(params.name)}”?`,
    summary: "They will stop following this workflow. You can teach it again any time.", detail: "", risky: true };
  return null;
}

/** A client desk step. The words come from the PC (native_views): the exact message and address from the client book, or a
 * routine's card exactly as it will be kept; never the model's own text. Without them the card says what kind of step it is. */
export function clientDeskView(tool: string, plain: string, params: Record<string, unknown>): AskView {
  if (tool === "routine_approve") {
    const who = /^(.{1,40}?) will do this by itself/.exec(plain)?.[1] ?? "your employee";
    return { kind: "team", title: `Let ${who} do this by itself from now on?`,
      summary: plain || "The routine's card could not be read. Say Not now and ask to see the card again.",
      detail: "", risky: false, allow: plain ? "Yes, every time" : "Allow", deny: "Not now" };
  }
  if (tool === "crm_send") return { kind: "tool", title: "Send this message to a client?",
    summary: plain || `A "${str(params.template).replace(/_/g, " ")}" message to a client in your book. The PC could not show the words; if unsure, say Don't send.`,
    detail: "", risky: true, allow: "Send", deny: "Don't send" };
  if (tool === "crm_payment") return { kind: "tool", title: "Record a payment?", summary: plain || "A payment against a fee bill. The PC could not show which; if unsure, say Don't record.",
    detail: "", risky: true, allow: "Record it", deny: "Don't record" };
  const titles: Record<string, string> = { crm_import: "Add these to your client book?", crm_contact: "Change a client's address?",
    crm_due_date: "Change a due date for every client?", crm_settings: "Change the client desk's settings?",
    crm_merge: "Merge these two client records?" };
  if (tool === "crm_settings" && !plain && !changesSomething(params))
    return { kind: "tool", title: "Read the client desk's settings?", summary: "Nothing changes.", detail: "", risky: false };
  return { kind: "tool", title: titles[tool] ?? "Allow this client desk step?", summary: plain || toolWords(tool), detail: "", risky: tool === "crm_contact" };
}

/** An Odoo step (native_odoo). The words come from the PC (native_views), and the PC checks the figures against Odoo before it acts.
 * A draft reaches nobody; confirming, posting, recording a payment and cancelling are marked as such and never auto-answered. */
export function odooView(tool: string, plain: string): AskView {
  if (tool === "odoo_routine_approve") {
    const who = /^(.{1,40}?) will do this by itself/.exec(plain)?.[1] ?? "your employee";
    return { kind: "team", title: `Let ${who} do this in your Odoo by itself from now on?`,
      summary: plain || "The routine's card could not be read. Say Not now and ask to see the card again.",
      detail: "", risky: false, allow: plain ? "Yes, every time" : "Allow", deny: "Not now" };
  }
  const commits: Record<string, [string, string, string]> = {
    odoo_confirm: ["Confirm this in your Odoo?", "Confirm", "Don't confirm"],
    odoo_post: ["Post this in your Odoo?", "Post it", "Don't post"],
    odoo_register_payment: ["Record a payment in your Odoo?", "Record it", "Don't record"],
    odoo_cancel: ["Cancel this draft in your Odoo?", "Cancel it", "Keep it"],
  };
  const commit = commits[tool];
  if (commit) return { kind: "tool", title: commit[0], detail: "", risky: true, allow: commit[1], deny: commit[2],
    summary: plain || `${toolWords(tool)} in your Odoo. The PC could not show the figures; if unsure, say ${commit[2]}.` };
  return { kind: "tool", title: "Save this draft in your Odoo?", detail: "", risky: false, allow: "Save draft", deny: "Not now",
    summary: plain || `${toolWords(tool)}: a draft in your Odoo. Nothing is sent, confirmed or posted.` };
}

/** An export desk step (native_export). The words come from the PC (native_views): the details as they will be saved, the payment
 * and what it settles, or the invoice being cancelled. Without a card of its own the owner saw the engine's raw tool line. */
export function exportView(tool: string, plain: string, params: Record<string, unknown>): AskView {
  if (tool === "export_setup" && !plain && !changesSomething(params))
    return { kind: "tool", title: "Read your export desk's details?", summary: "Nothing changes.", detail: "", risky: false };
  const asks: Record<string, [string, string, string, boolean]> = {
    export_setup: ["Save your export details?", "Save", "Not now", false],
    export_payment_no_document: ["Record a payment no bank document shows?", "Record it", "Don't record", true],
    export_match: ["Mark these invoices as paid?", "Mark paid", "Not now", true],
    export_cancel: ["Cancel this export invoice?", "Cancel it", "Keep it", true],
  };
  const ask = asks[tool] ?? ["Allow this export desk step?", "Allow", "Not now", false];
  return { kind: "tool", title: ask[0], detail: "", risky: ask[3], allow: ask[1], deny: ask[2],
    summary: plain || `${toolWords(tool)} on your export desk. The PC could not show the details; if unsure, say ${ask[2]}.` };
}

/** A settings tool called with nothing to set only reads what is saved (native_ask_policy.reads_settings_only). */
function changesSomething(params: Record<string, unknown>): boolean {
  return Object.values(params).some(value => value !== null && value !== undefined && value !== "");
}

/** A business book step (native_books). The words come from the PC (native_views): the draft, payment or change as the book holds it,
 * never the model's own text. Issuing, payments, stock and rate changes and cancelling are marked as such and never auto-answered. */
export function booksView(tool: string, plain: string): AskView {
  if (tool === "books_routine_approve") {
    const who = /^(.{1,40}?) will do this by itself/.exec(plain)?.[1] ?? "your employee";
    return { kind: "team", title: `Let ${who} do this in your business book by itself from now on?`,
      summary: plain || "The routine's card could not be read. Say Not now and ask to see the card again.",
      detail: "", risky: false, allow: plain ? "Yes, every time" : "Allow", deny: "Not now" };
  }
  const order = /^Confirm (sales|purchase) order/.test(plain);
  const asks: Record<string, [string, string, string, boolean]> = {
    books_confirm: [order ? "Confirm this order?" : "Issue this?", order ? "Confirm" : "Issue it", "Not now", true],
    books_payment: ["Record this payment?", "Record it", "Don't record", true],
    books_adjust: ["Change the stock?", "Change it", "Don't change", true],
    books_rate: ["Change a GST rate?", "Change it", "Keep it", true],
    books_cancel: ["Cancel this?", "Cancel it", "Keep it", true],
    books_setup: ["Save your business details?", "Save", "Not now", false],
  };
  const ask = asks[tool] ?? ["Allow this business book step?", "Allow", "Not now", false];
  return { kind: "tool", title: ask[0], detail: "", risky: ask[3], allow: ask[1], deny: ask[2],
    summary: plain || `${toolWords(tool)} in your business book. The PC could not show the figures; if unsure, say ${ask[2]}.` };
}

/** The agent asking for permission to use the owner's apps, in chat, with the time and apps spelled out. */
function accessView(params: Record<string, unknown>): AskView {
  const minutes = typeof params.minutes === "number" ? Math.max(5, Math.min(120, params.minutes)) : 30;
  const apps = Array.isArray(params.apps) ? params.apps.map(String).filter(Boolean) : [];
  return { kind: "computer", title: `Let Smara use ${apps.length ? apps.join(", ") : "your apps"} for ${minutes} minutes?`,
    summary: str(params.reason) || "Smara needs to open and use an app on this PC to do this.",
    detail: "It stops by itself after the time, or when you press Pause or Stop on the bar at the top of the screen (or Ctrl+Alt+Esc). "
      + `${STILL_ASKS} It never types passwords, OTPs or card numbers.`, risky: false,
    ...(apps.length ? { pictures: apps } : {}) };
}

// A command word counts only on its own, not as part of a name such as ".reading-copy" or "notes.md".
const DELETES = /(?<![\w.-])(remove-item|rm|del|erase|rmdir|rd|ri|clear-content|clear-recyclebin|shred|format-volume)(?![\w.-])|(?:\.|::)delete\(|\b(rmtree|unlink|rmsync|deletefile)\b/i;
const CHANGES = /(?<![\w.-])(set-content|add-content|out-file|new-item|copy-item|move-item|rename-item|copy|cp|move|mv|ren|mkdir|md|set-itemproperty|new-itemproperty|stop-process|stop-service|start-service|start-process|taskkill|shutdown|restart-computer|invoke-expression|iex|install-module|msiexec|reg add)(?![\w.-])|>/i;
const INTERNET = /\b(invoke-webrequest|invoke-restmethod|iwr|irm|curl|wget|start-bitstransfer|send-mailmessage|net\.webclient|httpclient)\b|https?:\/\//i;
const HIDDEN = /-e(?:nc(?:odedcommand)?)?\s+[A-Za-z0-9+/=]{16,}|frombase64string/i;
const HARMLESS_REDIRECT = /\d?>\s*\$null|\d>&\d|->|=>/gi;
const FILE_NAME = /^[^<>:*?$(){}]{1,100}\.(pdf|docx?|xlsx?|pptx?|csv|txt|md|json|png|jpe?g|webp|zip|exe|msi|bat|ps1|py)$/i;

/** A command in words the owner can act on (the phone shows the same). Never a promise that a command is harmless. */
export function commandWarning(request: { method: string; params: Record<string, unknown> }): string {
  if (request.method !== "item/commandExecution/requestApproval") return "";
  const raw = request.params.command;
  const command = Array.isArray(raw) ? raw.join(" ") : str(raw);
  const text = command.replace(HARMLESS_REDIRECT, " ");
  const found = ([[DELETES, "DELETE files"], [CHANGES, "create or change things on your PC"], [INTERNET, "use the internet"]] as const)
    .filter(([pattern]) => pattern.test(text)).map(([, words]) => words);
  const headline = HIDDEN.test(text) ? "This command has HIDDEN (encoded) contents. Don't allow it unless you know what it is."
    : found.length ? `This command can ${found.join(", and ")}.`
    : "Smara recognised no delete, change or internet step in this command, but it cannot check every effect.";
  // What the shell itself is given: its own quotes are not part of any file's name.
  const given = (/\s[-/]l?c(?:ommand)?\s+(["'])([\s\S]*)\1\s*$/i.exec(command)?.[2] ?? command).replace(/\\"/g, '"');
  // A name in quotes is one name, spaces and all.
  const quoted: string[] = [];
  const rest = given.replace(/"([^"]*)"|'([^']*)'/g, (all: string, double?: string, single?: string) => {
    const name = (double ?? single ?? "").split(/[\\/]/).pop() ?? "";
    return FILE_NAME.test(name) ? (quoted.push(name), " ") : all;
  });
  // Right after a folder separator, spaces belong to the file name; elsewhere they separate words.
  const pieces = [...rest.matchAll(/([\\/]?)([^\\/"'|;=,]+)/g)].flatMap(([, slash, run]) =>
    slash && !/\.(pdf|docx?|xlsx?|pptx?|csv|txt|md|json|png|jpe?g|webp|zip|exe|msi|bat|ps1|py)\s/i.test(run.trim()) ? [run.trim()] : run.split(/\s+/));
  const names = [...new Set([...quoted, ...pieces].filter(piece => FILE_NAME.test(piece) && !/^(powershell|pwsh|cmd)\.exe$/i.test(piece)))];
  return headline + (names.length ? `\nFiles it names: ${names.slice(0, 6).join(", ")}` : "");
}

/** An approval that sends a file off this PC, in words the owner can decide on (the phone shows the same); "" otherwise. */
export function uploadWarning(request: { method: string; params: Record<string, unknown> }): string {
  const p = request.params;
  if (request.method !== "mcpServer/elicitation/request" || str(p.serverName) !== "smara_readers") return "";
  const tool = /tool\s+"?([A-Za-z0-9_.-]+)"?/.exec(str(p.message))?.[1] ?? "";
  if (tool !== "image_analyze" && tool !== "document_ocr") return "";
  const meta = (p._meta && typeof p._meta === "object" ? p._meta : {}) as Record<string, unknown>;
  const given = (meta.tool_params && typeof meta.tool_params === "object" ? meta.tool_params : {}) as Record<string, unknown>;
  const path = str(given.path).slice(0, 300) || "an unnamed file";
  return tool === "image_analyze"
    ? `UPLOAD A PICTURE from your PC to the Gemma 4 picture model, through Smara's server (or Sarvam, if you saved your own Sarvam key), to read it: ${path}\nThe whole picture is sent, including any names, numbers or other private details on it.`
    : `UPLOAD A FILE from your PC to Sarvam, an outside AI service, to read its text: ${path}\nThe whole document is sent, including any private details in it. Sarvam may charge for this.`;
}

export type ChangedFile = { path: string; kind: string };

/** The files an edit is about to change (added by the PC, native_views.ChangedFiles); deletions first. */
export function changedFiles(value: unknown): ChangedFile[] {
  const rows = Array.isArray(value) ? value : [];
  return rows.flatMap(row => row && typeof row === "object" && str((row as ChangedFile).path)
    ? [{ path: str((row as ChangedFile).path), kind: str((row as ChangedFile).kind) || "update" }] : [])
    .sort((a, b) => Number(b.kind === "delete") - Number(a.kind === "delete"));
}

const fileName = (path: string): string => path.split(/[\\/]/).pop() || path;
const fileVerb = (kind: string): string => kind === "add" ? "Create" : kind === "delete" ? "Delete" : "Change";

/** "Change report.html" for one file, "Change 3 files: a.md, b.html and 1 more" for several. */
export function filesText(files: ChangedFile[]): string {
  if (!files.length) return "";
  if (files.length === 1) return `${fileVerb(files[0].kind)} ${fileName(files[0].path)}`;
  const deleted = files.filter(file => file.kind === "delete").length;
  const names = files.slice(0, 2).map(file => fileName(file.path)).join(", ");
  return `${deleted ? `Delete ${deleted} and change ${files.length - deleted}` : `Change ${files.length}`} files: ${names}${files.length > 2 ? ` and ${files.length - 2} more` : ""}`;
}

export function askView(request: { method: string; params: Record<string, unknown> }): AskView {
  const p = request.params;
  const reason = str(p.reason);
  if (request.method === "item/commandExecution/requestApproval") {
    const command = Array.isArray(p.command) ? p.command.join(" ") : str(p.command);
    const effects = commandWarning(request);
    return { kind: "command", title: "Run a command on this PC?", summary: effects + (reason ? `\n\nSmara's reason: ${reason}` : ""),
      detail: command.slice(0, 2000) + (str(p.cwd) ? `\n\nFolder: ${str(p.cwd)}` : ""),
      risky: RISKY.test(command) || /DELETE files|use the internet|HIDDEN/.test(effects) };
  }
  if (request.method === "item/fileChange/requestApproval") {
    const files = changedFiles(p.smara_files);
    const folder = str(p.grantRoot) ? `Folder: ${str(p.grantRoot)}` : "";
    if (!files.length) return { kind: "files", title: "Change files in this project?", summary: reason || "Smara wants to save changes to project files.",
      detail: folder, risky: false };
    const list = files.slice(0, 8).map(file => `${fileVerb(file.kind)} ${fileName(file.path)}`).join("\n") + (files.length > 8 ? `\nand ${files.length - 8} more` : "");
    return { kind: "files", title: `${files.length === 1 ? filesText(files) : `Save changes to ${files.length} files`}?`,
      summary: list + (reason ? `\n\nSmara's reason: ${reason}` : ""),
      detail: [...files.map(file => `${fileVerb(file.kind)}: ${file.path}`), folder].filter(Boolean).join("\n").slice(0, 2000),
      risky: files.some(file => file.kind === "delete") };
  }
  if (request.method === "item/permissions/requestApproval") {
    const wants = Object.keys((p.permissions as Record<string, unknown>) ?? {}).map(key => key === "network" ? "internet access" : key === "fileSystem" ? "access to more folders" : key);
    return { kind: "access", title: "Give Smara more access for this step?", summary: reason || `Smara asks for ${wants.join(" and ") || "more access"}.`, detail: "", risky: false };
  }
  const message = str(p.message);
  const server = str(p.serverName);
  const meta = (p._meta && typeof p._meta === "object" ? p._meta : {}) as Record<string, unknown>;
  const params = (meta.tool_params && typeof meta.tool_params === "object" ? meta.tool_params : {}) as Record<string, unknown>;
  const upload = uploadWarning(request);
  if (upload) return { kind: "tool", title: /A PICTURE/.test(upload) ? "Send a picture to be read?" : "Upload a file to Sarvam?",
    summary: upload, detail: str(params.question).slice(0, 2000), risky: true };
  const team = teamView(server, str(meta.tool_name) || toolFromTitle(str(meta.tool_title)), params, str(meta.smara_summary));
  if (team) return team;
  if (server === "smara_docs" && (str(meta.tool_name) || /tool\s+"?([A-Za-z0-9_.-]+)"?/.exec(message)?.[1]) === "file_replace") {
    return { kind: "files", title: `Replace ${str(params.path) || "your file"}?`,
      summary: `Smara made a new version (${str(params.new_version) || "a file in this project"}) and wants to put it in place of your file.\n\nYour present file is kept as a copy, so you can ask Smara for it back.`,
      detail: "", risky: false, allow: "Replace it", deny: "Keep mine" };
  }
  if (str(meta.tool_name) === "computer_request_access" || /computer_request_access/.test(message)) return accessView(params);
  // The engine only says which tool wants to run. For screen and browser steps the PC adds, from what was on screen, the
  // button or box, the app or site, and why it asks.
  const plain = str(meta.smara_summary);
  if (plain && (server === "smara_computer" || server === "smara_browser")) {
    const sends = /sends it to the website|\bSEND the file\b|replaces a file/.test(plain);
    return { kind: server === "smara_computer" ? "computer" : "browser", title: server === "smara_computer" ? "Let Smara do this on your PC?" : "Let Smara do this in the browser?",
      summary: plain, detail: message, risky: sends || RISKY.test(plain) };
  }
  if (server === "smara_crm") return clientDeskView(str(meta.tool_name) || parseToolMessage(message)?.tool || "", plain, params);
  if (server === "smara_odoo") return odooView(str(meta.tool_name) || parseToolMessage(message)?.tool || "", plain);
  if (server === "smara_books") return booksView(str(meta.tool_name) || parseToolMessage(message)?.tool || "", plain);
  if (server === "smara_export") return exportView(str(meta.tool_name) || parseToolMessage(message)?.tool || "", plain, params);
  if (plain && server === "smara_readers") {
    return { kind: "browser", title: "Open this web address?", summary: plain.replace(/^Open this web address\? /, ""), detail: message, risky: false };
  }
  if (server === "smara_computer" || server === "smara_browser") {
    // The page or window was no longer on file when the card was made: say what the step does from its own arguments, never the tool's name.
    const browser = server === "smara_browser";
    // The text being typed is not repeated: without the page there is no way to know the box is not a secret one.
    const action = str(params.action), ref = str(params.ref);
    const verb = action === "fill" ? "Type text into" : action === "select" ? "Choose an option in" : action === "check" ? "Tick" : "Click";
    const where = browser ? "on a web page in Smara's browser" : "on your PC";
    return { kind: browser ? "browser" : "computer", title: browser ? "Let Smara do this in the browser?" : "Let Smara do this on your PC?",
      summary: `${verb} ${ref ? `control number ${ref}` : "a control"} ${where}. Smara can no longer show which one it was; if you are unsure, say No.`, detail: "", risky: false };
  }
  const parsed = parseToolMessage(message);
  if (isConnectorServer(server)) {
    const tool = str(meta.tool_name) || parsed?.tool || "";
    const words = toolWords(tool);
    const args = Object.entries(params).slice(0, 6).map(([key, value]) => `${key}: ${typeof value === "string" ? value.slice(0, 200) : JSON.stringify(value).slice(0, 200)}`).join(String.fromCharCode(10));
    return { kind: "tool", title: `Let ${connectorLabel(server)} ${words || "do this"}?`, summary: message || `${connectorLabel(server)} · ${words}`, detail: args, risky: RISKY.test(`${words} ${message}`) };
  }
  if (parsed && /playwright|browser/i.test(server + parsed.tool)) {
    const verb = TOOL_WORDS[parsed.tool] ?? parsed.tool.replace(/^browser_/, "").replace(/_/g, " ");
    return { kind: "browser", title: `Let Smara ${verb} in the browser?`, summary: parsed.target || message, detail: message, risky: RISKY.test(message) };
  }
  if (parsed && /computer/i.test(server + parsed.tool)) {
    return { kind: "computer", title: "Let Smara use an app on this PC?", summary: parsed.target || message, detail: message, risky: RISKY.test(message) };
  }
  return { kind: "tool", title: "Allow this step?", summary: message || request.method, detail: server ? `Tool: ${server}${parsed ? ` · ${parsed.tool}` : ""}` : "", risky: RISKY.test(message) };
}
