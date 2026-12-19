import { invoke } from "@tauri-apps/api/core";
import type { LocalModelProfile, LocalCredentialSummary } from "./types";
import type { AgentRoster } from "./agents";
export type ProjectOptions = { tools_enabled: boolean; workers_enabled: boolean; browser_origins: string[] };
export type Project = { workspace: string; label: string; options?: ProjectOptions };
/** A login Smara may type on its own site (the password stays in the PC's protected vault and is never listed). */
export type SiteLogin = { host: string; username: string; updated_at: string };
export type NativeSetup = {
  preferences: { projects: Project[]; workspace: string; active_model: string; search_provider: string; site_logins?: SiteLogin[] };
  profiles: LocalModelProfile[];
  credentials: LocalCredentialSummary[];
  search: { provider: string; configured: boolean; network_tested: boolean; detail: string; credential_alias?: string; endpoint?: string };
  memory?: MemoryStatus;
  skills_roots?: string[];
  computer?: { enabled: boolean; expires: number | null };
  agents?: AgentRoster;
};
export type MemoryStatus = {
  enabled: boolean; user_id: string; scope: "project" | "personal"; configured: boolean;
  sdk_available: boolean; endpoint: string; network_tested: boolean; detail: string;
  writes: Record<string, number>; last_activity: { detail: string; updated: number } | null;
  level?: "disabled" | "unconfigured" | "ready" | "pending" | "warning";
  /** Memory that comes with the Smara account (the default once this PC is signed in). */
  account?: { signed_in: boolean; on: boolean; shop: string };
  /** What this PC uses right now: "smara" (account), "key" (the owner's own Syntarus key) or "" (none). */
  via?: "smara" | "key" | "";
};
export type NativeProbe = {
  kind: "model" | "search" | "memory"; ok: boolean; model?: string; elapsed_ms?: number; detail?: string;
  provider?: string; query?: string; result_count?: number;
};
export const nativeSettings = (operation = "bootstrap", values: Record<string, unknown> = {}) =>
  invoke<NativeSetup>("native_manage", { request: { operation, ...values } });
/** The window's first settings read. The app starts reading them the moment it launches, before this page exists, so this
 * usually returns at once; any later read starts a fresh one. */
export const nativeStartupSettings = () => invoke<NativeSetup>("native_startup_settings");
/** Memory through the Smara account: turn it on or off, switch it on by default after sign-in, or erase what Desktop shared. */
export const nativeAccountMemory = (action: "set" | "default" | "forget", enabled?: boolean) =>
  invoke<{ connected: boolean; shop: string; enabled: boolean }>("native_manage", { request: { operation: "hosted_memory", action, ...(enabled === undefined ? {} : { enabled }) } });
export const nativeProbe = (operation: "test_model" | "test_search" | "test_memory", values: Record<string, unknown> = {}) =>
  invoke<NativeProbe>("native_manage", { request: { operation, ...values } });
export function sameWorkspace(a: string, b: string): boolean {
  const normalize = (path: string) => {
    const value = path.replace(/^\\\\\?\\/, "").replace(/\\/g, "/").replace(/\/+$/, "");
    return /^[a-z]:\//i.test(value) || value.startsWith("//") ? value.toLowerCase() : value;
  };
  return !!a && !!b && normalize(a) === normalize(b);
}
