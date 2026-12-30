/** How much Smara may do on its own in a chat, like Claude Code's mode picker. Sending, paying, deleting and signing in
 *  ask the owner in every mode: those approvals come from Smara's own tools, not from this choice. */
export type PermissionMode = "ask" | "normal" | "plan";

/** The ids stay "ask" / "normal" / "plan" (saved on this PC and read by the browser helper); only the words the owner sees changed. */
export const MODES: { id: PermissionMode; label: string; note: string }[] = [
  { id: "ask", label: "Ask every step", note: "Smara asks before every command, file change and step on a website." },
  { id: "normal", label: "Auto", note: "Smara browses, clicks and types for you and works freely in this project. It still asks first before anything that sends, pays, deletes, signs in, or uploads or downloads a file." },
  { id: "plan", label: "Look only", note: "Smara only looks and suggests. Nothing on your PC or online is changed." },
];

export const DEFAULT_MODE: PermissionMode = "normal";
const STORAGE_KEY = "smara.permissionMode";

export function isMode(value: unknown): value is PermissionMode {
  return value === "ask" || value === "normal" || value === "plan";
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
  + "on the PC or online. The owner was not asked and did not refuse. Tell them what you would do, and that they can switch the mode "
  + "to Auto (the mode menu under the message box) to let you do it.";
