/** How much Smara may do on its own in a chat, like Claude Code's mode picker. Paying or ordering, passwords and codes, and
 *  deleting or overwriting the owner's files ask in every mode: those approvals come from Smara's own tools, not from this choice. */
export type PermissionMode = "ask" | "normal" | "full" | "plan";

/** The ids stay "ask" / "normal" / "plan" (saved on this PC and read by the browser helper); only the words the owner sees changed.
 *  "full" (Full auto, 31 Dec 2026, the owner's choice): no cards except money, passwords and codes, and deleting their files. */
export const MODES: { id: PermissionMode; label: string; note: string }[] = [
  { id: "ask", label: "Ask every step", note: "Smara asks before every command, file change and step on a website." },
  { id: "normal", label: "Auto", note: "Smara browses, clicks and types for you and works freely in this project. It still asks first before anything that sends, pays, deletes, signs in, or uploads or downloads a file." },
  { id: "full", label: "Full auto", note: "Smara does the work with no cards: it sends, posts, submits, opens pages and uses your apps on its own. It still asks before paying or ordering, typing a password, OTP or PIN, deleting or overwriting your files, and running anything outside its safe area." },
  { id: "plan", label: "Look only", note: "Smara only looks and suggests. Nothing on your PC or online is changed." },
];

export const DEFAULT_MODE: PermissionMode = "normal";
const STORAGE_KEY = "smara.permissionMode";

export function isMode(value: unknown): value is PermissionMode {
  return value === "ask" || value === "normal" || value === "full" || value === "plan";
}

/** The saved choice; the default when nothing (or something unreadable) is saved. */
export function loadMode(storage: Pick<Storage, "getItem"> | undefined): PermissionMode {
  try { const value = storage?.getItem(STORAGE_KEY); return isMode(value) ? value : DEFAULT_MODE; } catch { return DEFAULT_MODE; }
}

export function saveMode(storage: Pick<Storage, "setItem"> | undefined, mode: PermissionMode): void {
  try { storage?.setItem(STORAGE_KEY, mode); } catch { /* The choice still applies to this window. */ }
}

/** What each message is started with. Every mode names both values, so switching back from Plan restores writing. */
export function turnOverrides(mode: PermissionMode): { approvalPolicy: "untrusted" | "on-request"; sandboxPolicy: { type: "readOnly" } | { type: "workspaceWrite" } } {
  if (mode === "ask") return { approvalPolicy: "untrusted", sandboxPolicy: { type: "workspaceWrite" } };
  if (mode === "plan") return { approvalPolicy: "on-request", sandboxPolicy: { type: "readOnly" } };
  return { approvalPolicy: "on-request", sandboxPolicy: { type: "workspaceWrite" } };
}

/** What the browser helper is told when the mode changes. It reads the mode before every step (a chat can last hours),
 *  so Normal lets it click and type on a page by itself (anything that sends, pays, deletes or submits still shows the owner a
 *  card), Ask first shows a card for every step, and Plan only refuses every step. */
export function engineModeRequest(mode: PermissionMode): { operation: "browser_control"; action: "mode"; mode: PermissionMode } {
  return { operation: "browser_control", action: "mode", mode };
}

const ACTION_APPROVALS = new Set(["item/commandExecution/requestApproval", "item/fileChange/requestApproval", "item/permissions/requestApproval"]);

/** In Look only every request to change something is answered No at once, and Smara is told why (LOOK_ONLY_REASON). A step that
 *  only looks (opening or reading a page, asking to see the owner's apps; Smara's relay marks it `smara_looks`) still reaches the
 *  owner: the browser and screen tools refuse every click and typed word in this mode themselves. Questions still reach them too.
 *  30 Dec 2026: "open my Instagram page" in Look only was refused in 0 ms with no card, and Smara told the owner they had said No. */
export function planDeclines(mode: PermissionMode, method: string, params: Record<string, unknown>): boolean {
  if (mode !== "plan") return false;
  if (ACTION_APPROVALS.has(method)) return true;
  const meta = params._meta as Record<string, unknown> | undefined;
  return method === "mcpServer/elicitation/request" && meta?.codex_approval_kind === "mcp_tool_call" && meta?.smara_looks !== true;
}

/** What Smara is told when Look only stops a step: the truth, not "the owner rejected it". */
export const LOOK_ONLY_REASON = "Not run: the owner has Smara in Look only mode, which lets you look and suggest but not change anything "
  + "on the PC or online. The owner was not asked and did not refuse: Smara shows them a Switch to Auto button above the message box. "
  + "Do not try this again in this chat; tell them in one line what you would do.";

const WORKING_JOBS = new Set(["queued", "running", "awaiting_approval"]);
/** The note above the message box while Look only is on and something is working (this chat, or a teammate's job), with a
 *  Switch to Auto button: the mode menu alone was easy to miss (31 Dec 2026: a LinkedIn job was refused click after click). A
 *  screen or browser step that Look only stops waits a few seconds for that tap, then goes ahead. "" when there is nothing to say. */
export function lookOnlyNote(mode: PermissionMode, busy: boolean, jobStates: readonly string[]): string {
  if (mode !== "plan" || (!busy && !jobStates.some(state => WORKING_JOBS.has(state)))) return "";
  return "Look only is on, so Smara and your team can look but not click, type or change anything.";
}

/** What changes at once when the mode is changed while Smara is working: screen and browser steps read it before every step, the
 *  rest of this message keeps the files rule it started with. */
export function midTurnModeNote(mode: PermissionMode): string {
  return mode === "plan" ? "Look only: clicks and typing stop now; files and commands follow it from your next message."
    : mode === "normal" ? "Auto: clicks and typing go ahead now; files and commands follow it from your next message."
    : mode === "full" ? "Full auto: sending and posting go ahead now with no cards; paying, passwords and deleting still ask."
    : "Ask every step: each click asks you now; files and commands follow it from your next message.";
}

/** Every way of saying "don't ask" or "ask me again" that native_full_auto reads has one of these words in it (a Python test checks
 *  this against its own wording table). Other messages skip the trip to it, about a second each, so they go out at once. */
export const MENTIONS_ASKING = /ask|permission|approv|confirm|go-ahead|p(?:u|oo)chh?|पूछ|अनुमति|परमिशन/i;

/** What the app sends when the owner types or says something in a chat: their own words, read for "don't ask me before …" by code
 *  on this PC (native_full_auto). Only the message box and Talk call this; a teammate's report or a button's text never does. */
export function ownerWordsRequest(threadId: string, text: string): { operation: "browser_control"; action: "dont_ask_said"; thread_id: string; text: string } {
  return { operation: "browser_control", action: "dont_ask_said", thread_id: threadId, text: text.slice(0, 4000) };
}
