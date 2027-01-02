import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { TranscriptItem } from "./TranscriptItem";
import { INITIAL_WINDOW, visibleWindow, widenWindow } from "./transcriptWindow";
import { runtimeRestartNeeded } from "./nativeSettingsPolicy";
import "./ui/tokens.css";
import { AgentForm, type AgentDraft } from "./ui/AgentRoster";
import { ToolGroup } from "./ui/ToolCard";
import NativeFiles from "./ui/NativeFiles";
import HostedPanel from "./ui/HostedPanel";
import WelcomeSignIn from "./ui/WelcomeSignIn";
import { LOOK_ONLY_REASON, MENTIONS_ASKING, MODES, engineModeRequest, loadMode, lookOnlyNote, midTurnModeNote, ownerWordsRequest, planDeclines, saveMode, turnOverrides, type PermissionMode } from "./permissionMode";
import UpdateBanner from "./ui/UpdateBanner";
import LearnedPanel from "./ui/LearnedPanel";
import RoutinesPanel from "./ui/RoutinesPanel";
import AutomationsPanel from "./ui/AutomationsPanel";
import "./ui/learning.css";
import { SKILL_OFFER_MESSAGE, skillOffer } from "./learning";
import { plainError, type FixKind } from "./plainError";
import { isSmaraModel } from "./settingsModel";
import BrowserHandoff from "./ui/BrowserHandoff";
import { handoffsAsked, waitingBrowsers, type BrowserSessions } from "./handoff";
import { nothingRunning, whileClosing } from "./chatRelease";
import { applyRun, badgeFor, badgeText, opened, strongest, waitingChats, workingElsewhere, type Runs } from "./chatRuns";
import TeachPanel from "./ui/TeachPanel";
import HirePanel from "./ui/HirePanel";
import { EmptyChat } from "./ui/EmptyChat";
import { handedIn, jobNotices, needsYou, reportBackText, reportsDue, type Handed, type JobNotice } from "./jobNotices";
import BrowserPane from "./ui/BrowserPane";
import { pagesOpened } from "./liveBrowser";
import NativeTaskBoard from "./NativeTaskBoard";
import NativeApprovals from "./NativeApprovals";
import { EMPTY_ROSTER, agentById, agentNameProblem, chatConfigFor, chatsForAgent, chatsNewestFirst, developerInstructionsFor, threadTime, agentTone, type AgentRecord, type AgentRoster as RosterData } from "./agents";
import { groupTranscript } from "./toolCards";
import { hostedStatus, type HelperSnapshot } from "./hostedStatus";
import { invoke } from "@tauri-apps/api/core";
import NativeSettings from "./NativeSettings";
import { memoryShouldBeOn } from "./NativeMemorySettings";
import NativeVoice from "./NativeVoice";
import NativeTalk from "./NativeTalk";
import { askView, setTeamNames } from "./askCard";
import { loadVoiceAuto, saveVoiceAuto } from "./voiceFlow";
import { goalLabel, goalRequest, type Goal, type GoalList } from "./goalApi";
import NativeFilePreview from "./NativeFilePreview";
import NativeContextPicker from "./NativeContextPicker";
import { contextMessage, type ContextFile } from "./nativeContext";
import { loadAdvanced, saveAdvanced, showAdvanced, showModelPicker } from "./viewMode";
import { MAX_PICTURES, PICTURE_ACCEPT, PICTURE_ONLY_TEXT, isPicturePath, isPictureType, joinPath, modelReadsPictures, pastedPictures, pictureInput, preparePicture, textInput, type PendingPicture } from "./pictures";
import NativeTerminal from "./NativeTerminal";
import NativeChanges, { reviewRequest } from "./NativeChanges";
import TaskChat from "./TaskChat";
import { chatTask, takesGuidance } from "./taskChatView";
import { requestQuestions, waitingReason } from "./chatStatus";
import NativeAskCard from "./NativeAskCard";
import { attributed } from "./swiggy";
import type { ArchivedActions } from "./NativeArchived";
import { HIRE_STARTER, MANAGER_ID, blocksChat, changesTeam, initials, memberStatus, newMembers, sameRoster, splitRoster } from "./team";
import JobPanel from "./ui/JobPanel";
import { nativeAccountMemory, nativeSettings, nativeStartupSettings, sameWorkspace, type NativeSetup } from "./nativeApi";
import { NativeRpc, RpcOutcomeUnknown, type RpcMessage } from "./nativeRpc";
import { appendTerminalOutput, decodeTerminalOutput, encodeTerminalInput, terminalExecParams, type TerminalSession } from "./terminalProtocol";
import { APP_NOTE, activeTurn, approvalResponse, displayItem, displayRuntimeError, mergeItem, mergeWorkers, workerActivity, workerOutstanding, workerSnapshot, resumeStatus, routeMessage, supportsApproval, threadLabel, type NativeTurn, type ViewItem, type WorkerView } from "./nativeView";
import type { LocalModelProfile } from "./types";
import packageInfo from "../package.json";
import "./native-shell.css";
import "./native-design.css";
import "./ui/shell.css";
import "./ui/simple.css";
import "./ui/refresh.css";

type Item = ViewItem;
type Approval = { id: number | string; method: string; params: Record<string, unknown> };
type Question = { id: string; question: string; isSecret?: boolean; options?: { label: string; description: string }[] | null };
type Thread = { id: string; name?: string | null; preview?: string; updatedAt?: string | number; createdAt?: string | number };
type ChatSort = "recent" | "oldest";
const SLASH_COMMANDS = [
  { command: "/goal", label: "Autonomous goal", description: "Keep working in bounded cycles until the result is ready for your review." },
  { command: "/new", label: "New chat", description: "Start a fresh conversation." },
  { command: "/help", label: "Command help", description: "Show available Smara commands." },
];

function threadListOptions(workspace: string, sort: ChatSort, archived: boolean, cursor?: string | null) {
  return { limit: 50, cwd: workspace, cursor: cursor ?? undefined, archived,
    sortKey: sort === "recent" ? "updated_at" : "created_at", sortDirection: sort === "recent" ? "desc" : "asc" };
}

function goalTaskKind(prompt: string): "general" | "coding" | "research" | "mixed" {
  const value = prompt.toLowerCase();
  const research = /\b(research|analy[sz]e|analysis|investigat|sources?|market|buyers?|competitors?|latest|current|today|compare|report)\b/.test(value);
  const coding = /\b(code|coding|implement|fix|debug|tests?|build|refactor|program|software|repository|repo)\b/.test(value);
  return research && coding ? "mixed" : research ? "research" : coding ? "coding" : "general";
}

const GOAL_SUCCESS_CRITERIA = "Complete the requested outcome. Report evidence, completed work, checks performed, remaining gaps, and the next step. Do not claim completion without supporting evidence.";

function terminalError(reason: unknown): string {
  const message = String(reason);
  if (message.toLowerCase().includes("streaming command/exec is not supported with windows sandbox")) {
    return "This Windows runtime cannot stream a shell in its selected sandbox. No shell was started and Smara will not fall back to an unsandboxed process. Check MXC sandbox availability, then reconnect and retry.";
  }
  return message;
}

/** Right-pane tabs. The last one opened is saved in localStorage (for the next session's first open). */
/** True while the window is minimised or in the background: polling pauses then. (Guarded for test environments without a document.) */
const pageHidden = () => typeof document !== "undefined" && document.visibilityState === "hidden";
const HANDED_KEY = "smara.handedJobs";
const REPORTED_KEY = "smara.reportedJobs";
function readStored<T>(key: string, fallback: T): T {
  try { const value = typeof window === "undefined" ? null : window.localStorage.getItem(key); return value ? JSON.parse(value) as T : fallback; }
  catch { return fallback; }
}
function writeStored(key: string, value: unknown) {
  try { window.localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage may be blocked */ }
}
type Pane = "changes" | "terminal" | "browser" | "tasks" | "files" | "hosted" | "board" | "inbox" | "teach" | "learned" | "hire" | "routines" | "automations";
const PANE_KEY = "smara.lastPane";
/** Work that is not needed to show the first screen or send the first message (saving the mode, checking the sign-in, the first
 * task-list read) waits this long. Each of those starts a whole Python program on this PC, and starting them together with the
 * ones the first message needs made the first message wait for them. */
const SETTLE_BEFORE_BACKGROUND_WORK_MS = 3000;

const NATIVE_DEVELOPER_INSTRUCTIONS = [
  "You are Smara. Be honest about tool outcomes. Do not claim tests passed without evidence. Ask before external writes, payments, publishing, or messaging people.",
  "Work output-first: use tools to create requested files instead of repeatedly narrating future actions. Before a job of several steps, first say in one short line what you will do; after that give progress only when blocked, waiting, or needing approval. Never claim an artifact exists until you have created and verified it.",
  "For latest, current, today, news, or other time-sensitive questions, use current_time and web_search when those tools are available, then read relevant public source pages before answering. Do not pretend to have searched.",
  "Smara's web_search is built in; a separate Tavily MCP server is not required. Never inspect shell variables, credential files, or environment settings to find or reveal API keys, and never claim a key is missing based on shell probes. Never ask the user to paste a key into chat. If web_search is unavailable, direct them to Settings → Search & tools. If the provider rejects the saved key, say so and direct them to replace it there.",
].join(" ");

/** The engine's answer for a chat that exists but has nothing saved in it yet. */
const neverWritten = (reason: unknown) => /no rollout found for thread/i.test(String(reason));

export default function NativeApp() {
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsTab, setSettingsTab] = useState<"models" | "memory" | "tools" | "browser" | "archived">("models");
  const [goalWorking, setGoalWorking] = useState(false);
  const [currentGoal, setCurrentGoal] = useState<Goal | null>(null);
  const [goalServiceRunning, setGoalServiceRunning] = useState(false);
  const [goalServiceStarting, setGoalServiceStarting] = useState(false);
  const [goalServiceError, setGoalServiceError] = useState("");
  const [goalPollError, setGoalPollError] = useState("");
  const [goalPending, setGoalPending] = useState(false);
  const [settingsSaving, setSettingsSaving] = useState(false);
  const [setup, setSetup] = useState<NativeSetup | null>(null);
  const [addingProject, setAddingProject] = useState(false);
  const [projectPath, setProjectPath] = useState("");
  const [projectName, setProjectName] = useState("");
  const [workspace, setWorkspace] = useState("");
  const [profiles, setProfiles] = useState<LocalModelProfile[]>([]);
  const [profile, setProfile] = useState("");
  /** Signed in to the Smara account on this PC (null until known). Someone new sees the welcome sign-in first. */
  const [signedIn, setSignedIn] = useState<boolean | null>(null);
  const [ownKeyChosen, setOwnKeyChosen] = useState(false);
  /** Ask every step / Auto / Look only: applies from the next message; the ref lets incoming requests read it at once. */
  const [mode, setMode] = useState<PermissionMode>(() => loadMode(typeof window === "undefined" ? undefined : window.localStorage));
  const modeRef = useRef(mode); modeRef.current = mode;
  /** The browser helper reads the mode from this PC, not from the window: the owner's choice counts only once it is saved there. */
  const [modePending, setModePending] = useState(false);
  /** The owner hid the Look only note; it comes back when the mode changes. */
  const [lookOnlyHidden, setLookOnlyHidden] = useState(false);
  // Chats where Look only stopped a step: the Switch to Auto bar stays after the turn ends, so the owner can still see and use it.
  const [lookStopped, setLookStopped] = useState<string[]>([]);
  /** What the owner said this chat (or the job shown in it) is not to ask about, in their own words: the note above the message box. */
  const [dontAsk, setDontAsk] = useState<{ key: string; note: string }>({ key: "", note: "" });
  /** The owner typed or said `text` here: code on this PC reads it for "don't ask me before …" before the message goes to Smara, so
   *  the cards it raises already follow it. Never called for a teammate's report or a button's own words. */
  const noteOwnerWords = async (key: string, text: string) => {
    if (!MENTIONS_ASKING.test(text)) return;                      // nothing about asking in it: what was said before still holds
    try {
      const view = await invoke<{ note?: string }>("native_manage", { request: ownerWordsRequest(key, text) });
      setDontAsk({ key, note: view.note || "" });
    } catch { /* without it the cards ask, as before */ }
  };
  // The mode can be changed while Smara works (31 Dec 2026: the menu was locked during a job that Look only kept refusing):
  // screen and browser steps read it before every step, so a waiting step goes ahead on Switch to Auto.
  const changeMode = async (next: PermissionMode) => {
    setModePending(true);
    try {
      await invoke("native_manage", { request: engineModeRequest(next) });
      modeRef.current = next; setMode(next); saveMode(window.localStorage, next); setLookOnlyHidden(false);
      if (next !== "plan") setLookStopped([]);
      if (busyRef.current) setStatus(midTurnModeNote(next));
    } catch (reason) { setError("The mode was not changed (Smara could not save it on this PC): " + String(reason)); }
    finally { setModePending(false); }
  };
  useEffect(() => {
    // The mode the window starts with goes to the browser helper too; until it is saved there, the helper asks about every step.
    // It waits a moment: saving it starts a whole Python program, which would slow the first screen and the first message.
    const timer = setTimeout(() => {
      setModePending(true);
      void invoke("native_manage", { request: engineModeRequest(modeRef.current) })
        .catch(reason => setError("Smara could not save your mode on this PC, so website steps will ask first: " + String(reason)))
        .finally(() => setModePending(false));
    }, SETTLE_BEFORE_BACKGROUND_WORK_MS);
    return () => clearTimeout(timer);
  }, []);
  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [loadingThread, setLoadingThread] = useState(false);
  const [built, setBuilt] = useState<boolean | null>(null);
  const [terminalPlatformSupported, setTerminalPlatformSupported] = useState(false);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [chatSort, setChatSort] = useState<ChatSort>("recent");
  const [showArchived, setShowArchived] = useState(false);
  const [agentQuery, setAgentQuery] = useState("");
  /** Every background task, for the team's status lines in the sidebar. */
  const [teamGoals, setTeamGoals] = useState<Goal[]>([]);
  /** The task the owner opened from the board or a note; its chat shows it even when a newer one exists. */
  const [openedTask, setOpenedTask] = useState("");
  const [hiddenWaiting, setHiddenWaiting] = useState(() => new Set(readStored<string[]>("smara.waiting.hidden", [])));
  const hideWaiting = (key: string) => setHiddenWaiting(current => { const next = new Set(current).add(key); writeStored("smara.waiting.hidden", [...next].slice(-200)); return next; });
  const [taskRevision, setTaskRevision] = useState(0);
  const [jobOpen, setJobOpen] = useState(false);
  const [threadMenu, setThreadMenu] = useState("");
  const [threadActionBusy, setThreadActionBusy] = useState("");
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [threadId, setThreadId] = useState("");
  const [turnId, setTurnId] = useState("");
  const [busy, setBusy] = useState(false);
  /** Which chats are working, waiting or finished: the open one and every other, so several can run at once. */
  const [runs, setRuns] = useState<Runs>({});
  const runsRef = useRef<Runs>({}); runsRef.current = runs;
  const [activityClock, setActivityClock] = useState(Date.now());
  const [turnStartedAt, setTurnStartedAt] = useState<number | null>(null);
  const [uncertain, setUncertain] = useState(false);
  const [toolsEnabled, setToolsEnabled] = useState(true);
  const [workersEnabled, setWorkersEnabled] = useState(false);
  const [workers, setWorkers] = useState<WorkerView[]>([]);
  const [browserOrigins, setBrowserOrigins] = useState("*");
  const [draft, setDraft] = useState("");
  const [contextOpen, setContextOpen] = useState(false);
  const [contextFiles, setContextFiles] = useState<ContextFile[]>([]);
  const [pictures, setPictures] = useState<PendingPicture[]>([]);
  const [draggingFiles, setDraggingFiles] = useState(false);
  const [advancedChoice, setAdvancedChoice] = useState<boolean | null>(() => loadAdvanced(typeof window === "undefined" ? undefined : window.localStorage));
  const pictureInputRef = useRef<HTMLInputElement>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("Preparing project…");
  const [panel, setPanel] = useState<Pane | null>(null);
  const [morePanesOpen, setMorePanesOpen] = useState(false);
  const [plusOpen, setPlusOpen] = useState(false);
  const [railOpen, setRailOpen] = useState(() => typeof window === "undefined" || window.innerWidth > 860);
  const [voiceAuto, setVoiceAuto] = useState(() => loadVoiceAuto(typeof window === "undefined" ? undefined : window.localStorage));
  // Talk with Smara: hands-free, inside this chat (NativeTalk takes the message box's place). Everything said and answered is in the chat.
  const [talkOpen, setTalkOpen] = useState(false);
  useEffect(() => {
    if (!morePanesOpen && !plusOpen) return;
    const close = (event: MouseEvent) => { if (!(event.target as Element | null)?.closest?.(".tools-menu, .plus-menu")) { setMorePanesOpen(false); setPlusOpen(false); } };
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [morePanesOpen, plusOpen]);
  const [projectOpen, setProjectOpen] = useState(false);
  // Earlier conversations of the open agent, shown above the current one as one history.
  const [earlier, setEarlier] = useState<Item[]>([]);
  const [earlierState, setEarlierState] = useState<"none" | "loading" | "loaded">("none");
  const [roster, setRoster] = useState<RosterData>(EMPTY_ROSTER);
  /** "Kiran finished" notes above the message box; the first goal snapshot only sets the baseline. */
  const [finishedNotes, setFinishedNotes] = useState<JobNotice[]>([]);
  // Jobs handed out in a chat (team_delegate) and whether the manager has heard each one's report. Kept across restarts, so a
  // job that finishes while the owner is in another chat, or while Smara is closed, still reports when they come back.
  const handedRef = useRef<Handed>(readStored(HANDED_KEY, {}));
  const reportedRef = useRef(new Set<string>(readStored<string[]>(REPORTED_KEY, [])));
  // The open chat's finished jobs the manager has not heard about: the chat continues with each one once it is free.
  const [dueReports, setDueReports] = useState<{ thread: string; notes: JobNotice[] }>({ thread: "", notes: [] });
  const allGoalsRef = useRef<Goal[]>([]);
  const goalStatesRef = useRef<Record<string, string> | null>(null);
  const rosterRef = useRef(roster);
  rosterRef.current = roster;
  /** Employees who just joined (hired in chat): shown with a "New" badge and a short highlight. */
  const [freshIds, setFreshIds] = useState<string[]>([]);
  const rosterIdsRef = useRef<string[]>([]);
  useEffect(() => {
    setTeamNames(roster.roster);                 // approval cards name employees as the team shows them
    const ids = roster.roster.map(agent => agent.id);
    const before = rosterIdsRef.current;
    if (before.length) {
      const joined = newMembers(before, ids);
      if (joined.length) setFreshIds(current => [...current, ...joined]);
    }
    rosterIdsRef.current = ids;
  }, [roster]);
  /** Re-read the team from disk: Smara's team tools change it from the runtime, outside this window. */
  const refreshTeam = () => {
    void nativeSettings("agents", { action: "list" })
      .then(value => { if (value.agents) setRoster(current => sameRoster(current, value.agents!) ? current : value.agents!); })
      .catch(() => { /* Keep the team already shown. */ });
  };
  useEffect(() => {
    const focus = () => refreshTeam();
    window.addEventListener("focus", focus);
    return () => window.removeEventListener("focus", focus);
  }, []);
  const [inboxCount, setInboxCount] = useState(0);   // what the Approvals inbox last counted (hosted + tasks + this chat)
  const [selectedAgent, setSelectedAgent] = useState("");
  const [helper, setHelper] = useState<HelperSnapshot>(undefined);
  const reloadHelper = useRef<() => void>(() => undefined);
  const [previewPath, setPreviewPath] = useState<string | null>(null);
  const [terminalSession, setTerminalSession] = useState<TerminalSession | null>(null);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [reviewRevision, setReviewRevision] = useState(0);
  const [reviewNotice, setReviewNotice] = useState("");
  const [turnDiff, setTurnDiff] = useState("");
  const [canContinueTurn, setCanContinueTurn] = useState(false);
  const [editingPrompt, setEditingPrompt] = useState(false);
  const [copiedItemId, setCopiedItemId] = useState("");
  // How many of the newest transcript rows are rendered. Long chats show the latest 60 and reveal earlier rows on demand.
  const [visibleLimit, setVisibleLimit] = useState(INITIAL_WINDOW);
  useEffect(() => { setVisibleLimit(INITIAL_WINDOW); }, [threadId]);
  useEffect(() => { setEarlier([]); setEarlierState("none"); }, [threadId]);
  // What the owner said this chat is not to ask about, shown again when they open it.
  useEffect(() => {
    if (!threadId) { setDontAsk({ key: "", note: "" }); return; }
    let live = true;
    invoke<{ note?: string }>("native_manage", { request: { operation: "browser_control", action: "dont_ask_view", thread_id: threadId } })
      .then(view => { if (live) setDontAsk({ key: threadId, note: view.note || "" }); }, () => undefined);
    return () => { live = false; };
  }, [threadId]);
  // Helper status for the hosted chip and panel. Read on start and every 30 s; the helper itself is never touched here.
  useEffect(() => {
    const load = () => { void invoke<HelperSnapshot>("bridge_state").then(value => setHelper(value)).catch(() => setHelper(null)); };
    reloadHelper.current = load;
    load();
    const timer = setInterval(load, 30000);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    try { if (panel) localStorage.setItem(PANE_KEY, panel); } catch { /* storage may be blocked */ }
  }, [panel]);
  // Every path that loads settings (startup, saves, project switches) goes through `setup`, so the roster follows it.
  useEffect(() => {
    if (!setup?.agents) return;
    setRoster(setup.agents);
    setSelectedAgent(current => current || setup.agents!.default);
  }, [setup]);
  /** Tag a new chat with the agent that was selected when it was started. Failure leaves the chat in the default agent. */
  const assignChat = (chatId: string) => {
    const agent = selectedAgent || roster.default;
    void nativeSettings("agents", { action: "assign", thread_id: chatId, agent_id: agent })
      .then(value => { if (value.agents) setRoster(value.agents); })
      .catch(() => { /* The chat stays in the default agent. */ });
  };
  const [agentDraft, setAgentDraft] = useState<AgentDraft | null>(null);
  const [agentProblem, setAgentProblem] = useState("");
  const activeAgentId = selectedAgent || roster.default;
  const currentThread = threads.find(thread => thread.id === threadId);
  /** The active agent's conversations other than the open one, newest first. */
  const olderChats = chatsNewestFirst(threads, roster, activeAgentId).filter(chat => chat.id !== threadId);
  const openTask = (goal: Goal) => {
    setPanel(null); setOpenedTask(goal.id);
    if (goal.spec.origin_thread_id) { if (goal.spec.origin_thread_id !== threadId) void selectThread(goal.spec.origin_thread_id); setSettingsOpen(false); }
    // A task from the phone has no chat of its own: show it in a fresh Smara chat. Smara's newest chat can be another
    // background task's own working conversation (its raw brief and checkpoints).
    else if (goal.spec.from_phone) { setSelectedAgent(roster.default); setAgentDraft(null); setSettingsOpen(false); setJobOpen(false); newConversation(); }
    else openAgent(goal.spec.agent_id || roster.default);
  };
  /** Opening an agent shows its most recent conversation, the way a chat app opens a contact. */
  const openAgent = (id: string) => {
    setSelectedAgent(id); setAgentDraft(null); setSettingsOpen(false); setJobOpen(false);
    setPanel(current => current === "terminal" ? current : null);       // the board or a list would otherwise hide the chat just opened
    const latest = chatsNewestFirst(threads, roster, id)[0];
    if (latest) { if (latest.id !== threadId) void selectThread(latest.id); }
    else newConversation();
  };
  /** Adds the agent's earlier conversations above the open one, oldest first, each under a dated divider. */
  const loadEarlier = async () => {
    const client = clientRef.current;
    if (!client || !connected || olderChats.length === 0) return;
    setEarlierState("loading");
    try {
      const history: Item[] = [];
      for (const chat of [...olderChats].reverse()) {
        const read = await client.request<{ thread: { id: string; turns?: NativeTurn[] } }>("thread/read", { threadId: chat.id, includeTurns: true })
          .catch(reason => { if (neverWritten(reason)) return null; throw reason; });
        if (!read) continue;          // nothing was ever written in it
        history.push({ id: `history-${chat.id}`, kind: "separator", text: `${threadLabel(chat)} · ${new Date(threadTime(chat)).toLocaleDateString()}` });
        for (const turn of read.thread.turns ?? []) for (const entry of turn.items) history.push(displayItem(entry));
      }
      setEarlier(history); setEarlierState("loaded");
    } catch (reason) { setError(String(reason)); setEarlierState("none"); }
  };
  /** "+ Hire": the owner explains the job to Smara in chat; Smara asks what it needs and hires (with an approval card). */
  const hireInChat = () => {
    setSelectedAgent(MANAGER_ID); setAgentDraft(null); setSettingsOpen(false); setPanel(null); setJobOpen(false);
    if (threadRef.current && agentOfChatId(threadRef.current) !== MANAGER_ID) newConversation();
    else if (!threadRef.current) newConversation();
    setDraft(HIRE_STARTER);
    requestAnimationFrame(() => { const input = composerRef.current; if (input) { input.focus(); input.setSelectionRange(HIRE_STARTER.length, HIRE_STARTER.length); } });
  };
  /** Open a chat with the employee with words already in the box; the owner reads, finishes and sends them. */
  const teachInChat = (agentId: string, lesson: string) => {
    setSelectedAgent(agentId); setAgentDraft(null); setSettingsOpen(false); setPanel(null); setJobOpen(false);
    if (!threadRef.current || agentOfChatId(threadRef.current) !== agentId) newConversation();
    setDraft(lesson);
    requestAnimationFrame(() => { const input = composerRef.current; if (input) { input.focus(); input.style.height = "auto"; input.style.height = `${Math.min(input.scrollHeight, 260)}px`; } });
  };
  const agentOfChatId = (chatId: string) => roster.assignments[chatId] && agentById(roster, roster.assignments[chatId]) ? roster.assignments[chatId] : roster.default;
  const startNewAgent = () => { setAgentProblem(""); setAgentDraft({ name: "", role: "", icon: "", instructions: "", preset: false }); };
  const editAgent = (agent: AgentRecord) => { setAgentProblem(""); setAgentDraft({ id: agent.id, name: agent.name, role: agent.role, icon: agent.icon, instructions: agent.instructions, preset: agent.preset, voice: agent.voice }); };
  const selectAgent = (id: string) => { setSelectedAgent(id); setAgentDraft(null); };
  const submitAgent = async () => {
    if (!agentDraft) return;
    const message = agentNameProblem(agentDraft.name);
    if (message) { setAgentProblem(message); return; }
    setAgentProblem("");
    try { await saveAgent({ ...agentDraft, name: agentDraft.name.trim() }); setAgentDraft(null); }
    catch (reason) { setAgentProblem(String(reason)); }
  };
  /** Developer instructions for a new chat: the Smara rules, then the selected agent's own instructions. */
  const newChatInstructions = () => developerInstructionsFor(NATIVE_DEVELOPER_INSTRUCTIONS, agentById(roster, selectedAgent || roster.default));
  /** The tools this chat's employee may not use are left out of the engine for it (Hire page: what they can use). */
  const newChatConfig = () => freshChatConfig(selectedAgent || rosterRef.current.default);
  /** Read again each time: the limits name the owner's connectors, and one may have been added since the team was last loaded. */
  const freshChatConfig = async (agentId: string) => {
    const now = await nativeSettings("agents", { action: "list" }).then(value => value.agents, () => undefined);
    return chatConfigFor(agentById(now ?? rosterRef.current, agentId));
  };
  const saveAgent = async (draft: AgentDraft) => {
    const value = await nativeSettings("agents", { action: "save", agent: {
      ...(draft.id ? { id: draft.id } : {}), name: draft.name, role: draft.role, icon: draft.icon, instructions: draft.instructions, preset: draft.preset,
      ...(draft.voice ? { voice: draft.voice } : {}),
    } });
    if (value.agents) { setRoster(value.agents); setSelectedAgent(current => current || value.agents!.default); }
  };
  const openPane = (next: Pane) => setPanel(current => current === next ? null : next);
  const [slashSelection, setSlashSelection] = useState(0);
  const threadRef = useRef("");
  const clientRef = useRef<NativeRpc | null>(null);
  const terminalIdRef = useRef("");
  const terminalDecoderRef = useRef<TextDecoder | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const submitted = useRef("");
  /** The saved skill that was handed to the model with the message now running, counted as a success when the turn finishes fine. */
  const matchedSkillRef = useRef<{ agent: string; name: string } | null>(null);
  const [dismissedOffer, setDismissedOffer] = useState("");
  const submittedFiles = useRef<ContextFile[]>([]);
  const submittedPictures = useRef<PendingPicture[]>([]);
  const projectDrafts = useRef<Record<string, string>>({});
  const projectContexts = useRef<Record<string, ContextFile[]>>({});
  const projectPictures = useRef<Record<string, PendingPicture[]>>({});
  const previousTurn = useRef("");
  const activeTurnRef = useRef("");
  const busyRef = useRef(false);
  const lifecycleRef = useRef(false);
  const loadingThreadRef = useRef(false);
  const restoreThreadRef = useRef("");
  const openingRef = useRef("");
  const settingsPendingRef = useRef(false);
  const reviewBusyRef = useRef(false);
  const goalSubmittingRef = useRef(false);
  const goalReceiptRef = useRef<{ workspace: string; prompt: string; identity: string } | null>(null);
  const currentGoalRef = useRef<Goal | null>(null);
  const goalFingerprintRef = useRef("");
  const goalServiceStartedAtRef = useRef(0);
  const dismissedGoalsRef = useRef<Set<string>>(new Set());
  const streamDeltasRef = useRef(new Map<string, { kind: string; text: string }>());
  const terminalDeltasRef = useRef(new Map<string, { text: string; truncated: boolean }>());
  const streamDeltaTimerRef = useRef<number | null>(null);
  const scrollFrameRef = useRef<number | null>(null);
  /** Set when a conversation opens or the owner sends: the next render jumps to the newest message. */
  const stickRef = useRef(true);
  /** The chat was showing its newest message when the owner last scrolled (or never scrolled): new words keep it there, however
   *  long they are. Scrolling up to read stops that until they come back down or send. */
  const followRef = useRef(true);
  /** Projects without Git: turn Undo is skipped there instead of asked for on every message. */
  const noUndoRef = useRef(new Set<string>());
  /** One undo snapshot per chat that is working: two chats can run at the same time. */
  const turnSnapshots = useRef(new Map<string, { id: string; workspace: string; thread: string }>());
  /** The text of each chat's unsent message, so switching chats does not carry words into the wrong one. */
  const draftsRef = useRef<Record<string, string>>({});
  const threadsRef = useRef<Thread[]>([]);
  const lastNativeEventRef = useRef(Date.now());
  const liveWorkers = workers.some(workerOutstanding);
  const approvalRelevant = (approval: Approval) => typeof approval.params.threadId === "string"
    && (approval.params.threadId === threadRef.current || workers.some(worker => worker.id === approval.params.threadId));
  /** A request belongs to the open chat unless it came from a different chat of the list: those show as a badge on that chat. */
  const belongsHere = (approval: Approval) => typeof approval.params.threadId !== "string" || approval.params.threadId === threadId
    || workers.some(worker => worker.id === approval.params.threadId) || !threads.some(thread => thread.id === approval.params.threadId);
  const mineApprovals = approvals.filter(belongsHere);
  const foreignApprovals = approvals.filter(approval => !belongsHere(approval));
  threadsRef.current = threads;
  const itemsRef = useRef<Item[]>([]);
  const lastSentRef = useRef<Record<string, number>>({});
  itemsRef.current = items;
  const markReported = (ids: string[]) => {
    ids.forEach(id => reportedRef.current.add(id));
    writeStored(REPORTED_KEY, [...reportedRef.current].slice(-300));
  };
  /** Which of the open chat's handed-out jobs are due to report, from the jobs' current states (see jobNotices.reportsDue). */
  const refreshReportsRef = useRef(() => {});
  refreshReportsRef.current = () => {
    const thread = threadRef.current;
    if (!thread || loadingThreadRef.current) return;
    const handed = handedIn(itemsRef.current, thread, handedRef.current, Date.now() / 1000);
    if (JSON.stringify(handed) !== JSON.stringify(handedRef.current)) { handedRef.current = handed; writeStored(HANDED_KEY, handed); }
    const { due, read } = reportsDue(allGoalsRef.current, handed, thread, reportedRef.current, itemsRef.current,
      id => agentById(rosterRef.current, id || "")?.name || "Smara");
    if (read.length) markReported(read);
    setDueReports(current => current.thread === thread && current.notes.map(n => n.goalId).join() === due.map(n => n.goalId).join() ? current : { thread, notes: due });
  };

  const applyGoalSnapshot = (value: GoalList) => {
    const allGoals = value.goals || [];
    const goals = allGoals.filter(g => !dismissedGoalsRef.current.has(g.id));
    const activeGoal = value.current_goal && !dismissedGoalsRef.current.has(value.current_goal.id)
      ? value.current_goal
      : goals.find(goal => !["completed", "stopped"].includes(goal.state)) ?? null;
    const latest = activeGoal ?? (
      currentGoalRef.current && goals.some(g => g.id === currentGoalRef.current?.id)
        ? goals.find(g => g.id === currentGoalRef.current?.id) ?? null
        : null
    );
    // A task from the phone runs in its own project folder, so it never holds this chat.
    setGoalWorking(blocksChat(allGoals.filter(goal => !goal.spec.from_phone)) || (!!value.current_goal?.lease && value.current_goal.spec.sandbox === "workspace-write"));
    setTeamGoals(allGoals);
    const seen = jobNotices(goalStatesRef.current, allGoals, id => agentById(rosterRef.current, id || "")?.name || "Smara");
    goalStatesRef.current = seen.states;
    allGoalsRef.current = allGoals;
    refreshReportsRef.current();
    if (seen.notices.length) setFinishedNotes(current => [...current, ...seen.notices.filter(note => !current.some(old => old.id === note.id))].slice(-3));
    setGoalServiceRunning(!!value.service.running);
    if (value.service.running) {
      setGoalServiceStarting(false); setGoalServiceError(value.service.online === false ? "Network offline · queued work waits; interrupted actions are not replayed." : ""); setGoalPollError("");
      goalServiceStartedAtRef.current = 0;
    } else if (goalServiceStartedAtRef.current && Date.now() - goalServiceStartedAtRef.current > 30_000) {
      setGoalServiceStarting(false);
      setGoalServiceError("The background worker did not report ready. Retry it or restart Smara; your goal is still saved.");
      goalServiceStartedAtRef.current = 0;
    }
    if (!latest) {
      goalFingerprintRef.current = "";
      currentGoalRef.current = null;
      setCurrentGoal(current => current === null ? current : null);
      return;
    }
    const fingerprint = JSON.stringify([latest.id, latest.state, latest.lease, latest.cycles, latest.requests,
      latest.token_estimate, latest.detail, latest.updated, latest.checkpoint, latest.approvals?.map(item => item.id),
      latest.events?.at(-1)?.seq]);
    if (fingerprint !== goalFingerprintRef.current) {
      goalFingerprintRef.current = fingerprint;
      currentGoalRef.current = latest;
      setCurrentGoal(latest);
      const message = latest.state === "running" ? (latest.detail || `Working · cycle ${latest.cycles}`)
        : latest.state === "queued" ? (latest.detail || "Queued · waiting for the background worker")
        : latest.state === "awaiting_approval" ? "Waiting for your approval in Smara"
        : latest.detail || `Goal ${goalLabel(latest.state).toLowerCase()}`;
      setItems(current => {
        const id = `goal-start-${latest.id}`;
        const index = current.findIndex(item => item.id === id);
        if (index < 0 || current[index].text === message) return current;
        return current.map(item => item.id === id ? { ...item, text: message } : item);
      });
    }
  };

  const firstGoalRead = useRef(true);
  useEffect(() => {
    let disposed = false, timer: number | undefined, pending = false;
    const poll = async () => {
      if (disposed || pending || !workspace) return;
      if (pageHidden()) { timer = setTimeout(() => void poll(), 15_000); return; }     // nobody is looking: do not start a helper process every few seconds
      pending = true;
      try {
        const value = await goalRequest<GoalList>("list", { workspace, with_phone: true });
        if (!disposed) { applyGoalSnapshot(value); setGoalPollError(""); }
      } catch {
        if (!disposed) setGoalPollError("Could not refresh task status. The saved task is safe; Smara will retry.");
      } finally {
        pending = false;
        if (!disposed) {
          const active = currentGoalRef.current && !["completed", "stopped"].includes(currentGoalRef.current.state);
          timer = setTimeout(() => void poll(), active ? 2500 : 15_000);
        }
      }
    };
    // The first read waits a moment (see SETTLE_BEFORE_BACKGROUND_WORK_MS); later reads follow the usual rhythm.
    timer = setTimeout(() => void poll(), firstGoalRead.current ? SETTLE_BEFORE_BACKGROUND_WORK_MS : 0);
    if (workspace) firstGoalRead.current = false;
    return () => { disposed = true; if (timer !== undefined) clearTimeout(timer); };
  }, [workspace]);

  useEffect(() => {
    if (!goalServiceStarting) return;
    const timer = setInterval(() => {
      if (goalServiceStartedAtRef.current && Date.now() - goalServiceStartedAtRef.current > 30_000) {
        setGoalServiceStarting(false);
        setGoalServiceError("The background worker did not report ready. Retry it or restart Smara; your goal is still saved.");
        goalServiceStartedAtRef.current = 0;
      }
    }, 1000);
    return () => clearInterval(timer);
  }, [goalServiceStarting]);

  const goalAction = async (action: string, values: Record<string, unknown> = {}) => {
    if (goalPending) return false;
    setGoalPending(true);
    try {
      if (action === "start_service") {
        const service = await goalRequest<{ running?: boolean; starting?: boolean }>(action, values);
        setGoalServiceRunning(!!service.running);
        setGoalServiceStarting(!!service.starting);
        setGoalServiceError(service.running || service.starting ? "" : "Background worker is not running.");
        goalServiceStartedAtRef.current = service.starting ? Date.now() : 0;
      } else await goalRequest(action, values);
      const value = await goalRequest<GoalList>("list", { workspace, with_phone: true });
      applyGoalSnapshot(value);
      setError("");
      return true;
    } catch (reason) {
      if (action === "start_service") setGoalServiceError(String(reason));
      else setError(String(reason));
      return false;
    }
    finally { setGoalPending(false); }
  };

  const startGoal = async (rawPrompt: string) => {
    const prompt = rawPrompt.replace(/^\/goal\s*/i, "").trim();
    if (!prompt) { setError("Add the goal prompt after /goal."); return; }
    if (!workspace || !profile) { setError("Choose a project and model before starting a goal."); return; }
    const taskKind = goalTaskKind(prompt);
    // A prompt that explicitly asks for coding work must be able to produce
    // edits; the native workspace sandbox and on-request approvals still apply.
    const sandbox = taskKind === "coding" || taskKind === "mixed" ? "workspace-write" : "read-only";
    if (goalSubmittingRef.current) return;
    goalSubmittingRef.current = true;
    setGoalPending(true);
    if (!goalReceiptRef.current || goalReceiptRef.current.workspace !== workspace || goalReceiptRef.current.prompt !== prompt) {
      goalReceiptRef.current = { workspace, prompt, identity: crypto.randomUUID().replaceAll("-", "") };
    }
    const identity = goalReceiptRef.current.identity;
    try {
      if (!connected && !await connect()) throw new Error("Connect to the selected project before starting this goal.");
      if (!threadRef.current) {
        const client = clientRef.current;
        if (!client) throw new Error("The native chat session is not ready.");
        const result = await client.request<{ thread: Thread }>("thread/start", {
          cwd: workspace, approvalPolicy: "on-request", developerInstructions: newChatInstructions(), config: await newChatConfig(),
        });
        threadRef.current = result.thread.id; assignChat(result.thread.id);
        setThreadId(result.thread.id);
        setThreads(current => [result.thread, ...current.filter(thread => thread.id !== result.thread.id)]);
        void client.request("thread/name/set", { threadId: result.thread.id, name: prompt.slice(0, 72) }).catch(() => {});
      }
      const selectedProject = setup?.preferences.projects.find(item => sameWorkspace(item.workspace, workspace));
      const created = await goalRequest<Goal>("create", {
        identity, workspace, profile_id: profile, objective: prompt, origin_thread_id: threadRef.current,
        success_criteria: GOAL_SUCCESS_CRITERIA, task_kind: taskKind,
        sandbox, options: selectedProject?.options ?? {},
      });
      goalReceiptRef.current = null;
      goalFingerprintRef.current = "";
      currentGoalRef.current = created;
      setCurrentGoal(created);
      setDraft(value => value.trim() === rawPrompt.trim() ? "" : value);
      setItems(value => [...value,
        { id: `goal-user-${created.id}`, kind: "user", text: prompt },
        { id: `goal-start-${created.id}`, kind: "assistant", text: "Queued · starting the background worker…" },
      ]);
      try {
        const service = await goalRequest<{ running?: boolean; starting?: boolean }>("start_service");
        setGoalServiceRunning(!!service.running);
        setGoalServiceStarting(!!service.starting);
        setGoalServiceError(service.running || service.starting ? "" : "Background worker is not running.");
        goalServiceStartedAtRef.current = service.starting ? Date.now() : 0;
        applyGoalSnapshot(await goalRequest<GoalList>("list", { workspace, with_phone: true }));
        setError("");
      } catch (reason) {
        setGoalServiceRunning(false); setGoalServiceStarting(false);
        setGoalServiceError(`Goal saved, but background work did not start: ${String(reason)}`);
      }
    } catch (reason) { setError(String(reason)); }
    finally { goalSubmittingRef.current = false; setGoalPending(false); }
  };

  const reviewPending = (pending: boolean) => { reviewBusyRef.current = pending; setReviewBusy(pending); };
  /** Seals the undo snapshot of a finished turn. `quiet` is for a chat the owner is not looking at: no spinner, no notice. */
  const sealTurn = async (thread = threadRef.current, quiet = false) => {
    const snapshot = turnSnapshots.current.get(thread);
    if (!snapshot) { if (!quiet) setReviewRevision(value => value + 1); return; }
    turnSnapshots.current.delete(thread);
    if (!quiet) reviewPending(true);
    try {
      await reviewRequest(snapshot.workspace, "seal", { snapshot: snapshot.id });
      if (!quiet) setReviewNotice("");
    } catch (reason) { if (!quiet) setReviewNotice(`Last-turn Undo is unavailable for this run: ${String(reason)}. Current Git changes remain reviewable.`); }
    finally { if (!quiet) reviewPending(false); setReviewRevision(value => value + 1); }
  };

  const updateItem = (id: string, kind: string, text: string, append = false, itemStatus?: string) => {
    setItems(current => mergeItem(current, { id, kind, text, status: itemStatus }, append));
  };
  const flushStreamDeltas = () => {
    if (streamDeltaTimerRef.current !== null) {
      clearTimeout(streamDeltaTimerRef.current);
      streamDeltaTimerRef.current = null;
    }
    const itemDeltas = [...streamDeltasRef.current.entries()];
    streamDeltasRef.current.clear();
    const terminalDeltas = [...terminalDeltasRef.current.entries()];
    terminalDeltasRef.current.clear();
    if (itemDeltas.length) setItems(current => itemDeltas.reduce((items, [id, value]) =>
      mergeItem(items, { id, kind: value.kind, text: value.text }, true), current));
    for (const [id, value] of terminalDeltas) setTerminalSession(current =>
      current?.id === id ? appendTerminalOutput(current, value.text, value.truncated) : current);
  };
  const scheduleStreamFlush = () => {
    if (streamDeltaTimerRef.current === null) {
      // Coalesce bursty token/output IPC events into at most ~13 UI updates/s.
      streamDeltaTimerRef.current = setTimeout(flushStreamDeltas, 75);
    }
  };
  const queueItemDelta = (id: string, kind: string, text: string) => {
    if (!id || !text) return;
    const previous = streamDeltasRef.current.get(id);
    streamDeltasRef.current.set(id, { kind, text: (previous?.text ?? "") + text });
    scheduleStreamFlush();
  };
  const queueTerminalDelta = (id: string, text: string, truncated: boolean) => {
    if (!id || !text) return;
    const previous = terminalDeltasRef.current.get(id);
    terminalDeltasRef.current.set(id, { text: (previous?.text ?? "") + text, truncated: truncated || previous?.truncated === true });
    scheduleStreamFlush();
  };
  const copyMessage = async (item: Item) => {
    try {
      await navigator.clipboard.writeText(item.text);
      setCopiedItemId(item.id);
      setTimeout(() => setCopiedItemId(current => current === item.id ? "" : current), 1600);
    } catch { setError("Clipboard is unavailable"); }
  };
  /** A starter prompt fills the composer for the owner to review, then send. */
  const pickStarter = (text: string) => {
    setDraft(text);
    requestAnimationFrame(() => composerRef.current?.focus());
  };
  const editMessage = (text: string) => {
    setDraft(text); setEditingPrompt(true);
    requestAnimationFrame(() => composerRef.current?.focus());
  };
  const dropPictures = (sent: PendingPicture[]) => {
    if (sent.length) setPictures(current => current.filter(picture => !sent.some(gone => gone.id === picture.id)));
  };
  /** Pictures that were pasted, dropped or chosen wait above the message box until it is sent. */
  const addPictures = async (files: File[]) => {
    if (!files.length) return;
    setError("");
    const room = Math.max(0, MAX_PICTURES - pictures.length), ready: PendingPicture[] = [], problems: string[] = [];
    if (files.length > room) problems.push(`Up to ${MAX_PICTURES} pictures go with one message.`);
    for (const file of files.slice(0, room)) {
      try { ready.push({ id: crypto.randomUUID(), name: file.name || "Pasted picture", dataUrl: await preparePicture(file) }); }
      catch (reason) { problems.push(reason instanceof Error ? reason.message : String(reason)); }
    }
    setPictures(current => [...current, ...ready].slice(0, MAX_PICTURES));
    if (problems.length) setError(problems.join(" "));
  };
  /** What goes to the model: the words, then each picture. A new picture is first saved in the project, so Smara can use the file too. */
  const messageInput = async (words: string, files: ContextFile[], added: PendingPicture[], skillBlock = "") => {
    const chosen = files.filter(file => !file.directory && isPicturePath(file.path)).slice(0, Math.max(0, MAX_PICTURES - added.length));
    for (const picture of added) picture.saved ??= await invoke<string>("native_save_picture", { workspace, picture: picture.dataUrl });
    const paths = [...added.map(picture => picture.saved!), ...chosen.map(file => file.path)];
    const text = contextMessage(words, files, new Set(chosen.map(file => file.path)));
    return [textInput(skillBlock ? `${text}\n\n${skillBlock}` : text), ...paths.map(path => pictureInput(joinPath(workspace, path)))];
  };
  const accepted = () => {
    const text = submitted.current;
    if (text) {
      setDraft(current => current === text ? "" : current);
      const sentPaths = new Set(submittedFiles.current.map(file => file.path));
      setContextFiles(current => current.filter(file => !sentPaths.has(file.path)));
      dropPictures(submittedPictures.current);
      setThreads(current => current.map(thread => thread.id === threadRef.current && !thread.preview ? { ...thread, preview: text } : thread));
    }
    submitted.current = ""; submittedFiles.current = []; submittedPictures.current = []; setUncertain(false); setEditingPrompt(false);
  };

  const receive = (message: RpcMessage) => {
    const params = message.params ?? {};
    if (["item/started", "item/completed", "turn/completed", "smara/runtimeStopped"].includes(message.method ?? "")) flushStreamDeltas();
    if (message.method === "smara/runtimeStopped") setRuns({});
    else if (message.method === "turn/started" || message.method === "turn/completed") setRuns(current => applyRun(current, message, threadRef.current, Date.now()));
    if (message.method === "command/exec/outputDelta") {
      const processId = String(params.processId ?? "");
      if (!processId || processId !== terminalIdRef.current) return;
      try {
        const delta = decodeTerminalOutput(String(params.deltaBase64 ?? ""), terminalDecoderRef.current ?? new TextDecoder());
        queueTerminalDelta(processId, delta, params.capReached === true);
      } catch {
        setTerminalSession(current => current?.id === processId ? { ...current, error: "Terminal output could not be decoded." } : current);
      }
      return;
    }
    const route = routeMessage(message, threadRef.current);
    if (route === "resolved") {
      setApprovals(current => current.filter(item => item.id !== params.requestId));
      return;
    }
    if (route === "request") {
      lastNativeEventRef.current = Date.now();
      if (planDeclines(modeRef.current, message.method!, params)) {
        // Look only: nothing is changed. The model is told why (not "the owner rejected it") and carries on with its plan.
        void clientRef.current?.respond(message.id!, approvalResponse(message.method!, params, false, LOOK_ONLY_REASON)).catch(reason => setError(String(reason)));
        const stoppedIn = typeof params.threadId === "string" ? params.threadId : threadRef.current;
        if (stoppedIn) setLookStopped(current => current.includes(stoppedIn) ? current : [...current, stoppedIn]);
        // A command or file change can only be declined, with no reason, and Smara then told the owner "you declined" (31 Dec
        // 2026). The running turn is told the truth as an app note.
        const turnId = typeof params.turnId === "string" ? params.turnId : activeTurnRef.current;
        if (!message.method!.startsWith("mcpServer/") && stoppedIn && turnId)
          void clientRef.current?.request("turn/steer", { threadId: stoppedIn, expectedTurnId: turnId,
            input: [textInput(APP_NOTE + LOOK_ONLY_REASON)] }).catch(() => undefined);
        setStatus("Look only: Smara suggested a change and did not make it");
        return;
      }
      const askedBy = typeof params.threadId === "string" ? params.threadId : "";
      const fromAnotherChat = !!askedBy && askedBy !== threadRef.current && threadsRef.current.some(thread => thread.id === askedBy);
      if (!fromAnotherChat) setSettingsOpen(false);
      setApprovals(current => [...current.filter(item => item.id !== message.id), { id: message.id!, method: message.method!, params }]);
      if (!fromAnotherChat) setStatus("Waiting for your response");
      return;
    }
    if (route === "ignore") {
      // Another chat finished its turn while the owner was elsewhere: close its undo snapshot, the sidebar flags it.
      if (message.method === "turn/completed" && typeof params.threadId === "string" && threadsRef.current.some(thread => thread.id === params.threadId)) {
        void sealTurn(params.threadId, true);
        const finishedTurn = (params.turn as { id?: string } | undefined)?.id;
        setApprovals(current => current.filter(item => !(item.params.threadId === params.threadId && item.params.turnId === finishedTurn)));
      }
      setWorkers(current => workerActivity(current, message, Date.now()));
      return;
    }
    lastNativeEventRef.current = Date.now();
    if (message.method === "turn/diff/updated") {
      setTurnDiff(String(params.diff ?? ""));
    } else if (message.method === "item/agentMessage/delta") {
      queueItemDelta(String(params.itemId), "assistant", String(params.delta ?? ""));
    } else if (message.method === "item/commandExecution/outputDelta") {
      queueItemDelta(String(params.itemId), "commandExecution", String(params.delta ?? ""));
    } else if (message.method === "item/started" || message.method === "item/completed") {
      const item = params.item as Record<string, unknown> | undefined;
      if (!item) return;
      setWorkers(current => mergeWorkers(current, item));
      if (message.method === "item/completed" && changesTeam(item)) refreshTeam();
      setItems(current => mergeItem(current, displayItem(item), false, message.method === "item/started"));
    } else if (message.method === "turn/started") {
      const turn = params.turn as { id: string };
      setCanContinueTurn(false);
      accepted(); activeTurnRef.current = turn.id; busyRef.current = true;
      setTurnId(turn.id); setBusy(true); setTurnStartedAt(Date.now()); setStatus("Working");
    } else if (message.method === "turn/completed") {
      const turn = params.turn as { id: string; status: string; error?: { message?: string } };
      if (activeTurnRef.current && turn.id !== activeTurnRef.current) return;
      if (!activeTurnRef.current && submitted.current && turn.id === previousTurn.current) return;
      previousTurn.current = turn.id; activeTurnRef.current = ""; busyRef.current = false;
      setCanContinueTurn(turn.status === "interrupted" || turn.status === "failed");
      accepted(); setBusy(false); setTurnId("");
      const usedSkill = matchedSkillRef.current; matchedSkillRef.current = null;
      if (usedSkill && turn.status === "completed") void invoke("native_manage", { request: { operation: "agents", action: "skill_success", agent_id: usedSkill.agent, name: usedSkill.name } }).catch(() => undefined);
      // A parent completing must not discard a worker's outstanding request.
      // Native serverRequest/resolved is the authority for request lifetime.
      setApprovals(current => current.filter(item => !(item.params.threadId === params.threadId && item.params.turnId === turn.id)));
      setStatus(turn.status);
      if (turn.status !== "completed" && turn.error?.message) setError(displayRuntimeError(turn.error.message));
      refreshTeam();
      void sealTurn();
    } else if (message.method === "error" || message.method === "smara/runtimeError") {
      setError(displayRuntimeError(params.message ?? (params.error as { message?: string })?.message ?? "Native runtime error"));
    } else if (message.method === "smara/runtimeStopped") {
      activeTurnRef.current = ""; busyRef.current = false;
      setConnected(false); setBusy(false); setUncertain(false); setApprovals([]); setStatus("Runtime stopped; unfinished work is not reported as complete");
      setWorkers(current => current.map(worker => workerOutstanding(worker) ? { ...worker, status: "shutdown", activity: "Owning runtime exited; not reported as completed" } : worker));
      setTerminalSession(current => current && ["starting", "running", "stopping"].includes(current.status) ? { ...current, status: "stopped", error: "The native runtime disconnected; its shell was stopped too." } : current);
    }
  };

  useEffect(() => {
    const trackGoal = !!currentGoal && !["completed", "stopped"].includes(currentGoal.state);
    if (!busy && !liveWorkers && !goalWorking && !goalServiceStarting && !trackGoal) return;
    const timer = setInterval(() => setActivityClock(Date.now()), busy ? 1000 : 15_000);
    return () => clearInterval(timer);
  }, [busy, liveWorkers, goalWorking, goalServiceStarting, currentGoal?.id, currentGoal?.state]);

  useEffect(() => () => {
    if (streamDeltaTimerRef.current !== null) clearTimeout(streamDeltaTimerRef.current);
    if (scrollFrameRef.current !== null) { cancelAnimationFrame(scrollFrameRef.current); scrollFrameRef.current = null; }   // a frame left marked would stop all scrolling
  }, []);

  // Some app-server clients are not subscribed to child transcript events.
  // Read only the latest turn summary, not all historical tool outputs. Never
  // resume a child, resend work, or overlap polling rounds.
  const workerIds = workers.filter(workerOutstanding).map(worker => worker.id).join(",");
  useEffect(() => {
    const client = clientRef.current;
    if (!connected || !client || !workerIds) return;
    const generation = client.generation, parent = threadRef.current;
    let disposed = false, pending = false;
    const poll = async () => {
      if (disposed || pending || !client.generation) return;
      pending = true;
      try {
        for (const id of workerIds.split(",")) {
          if (disposed) break;
          try {
            const result = await client.request<{ data: NativeTurn[] }>("thread/turns/list", { threadId: id, limit: 1, sortDirection: "desc", itemsView: "summary" }, 10000);
            if (disposed || client !== clientRef.current || client.generation !== generation || parent !== threadRef.current) return;
            const turn = result.data?.[0];
            if (turn) setWorkers(current => workerSnapshot(current, id, turn, Date.now()));
          } catch {
            if (!disposed) setWorkers(current => current.map(worker => worker.id === id ? { ...worker, activity: "Status unavailable — use Check status" } : worker));
          }
        }
      } finally { pending = false; }
    };
    void poll();
    const timer = setInterval(() => void poll(), 15000);
    return () => { disposed = true; clearInterval(timer); };
  }, [connected, threadId, workerIds]);

  useEffect(() => {
    let disposed = false;
    void Promise.all([nativeStartupSettings(), invoke<{ built: boolean; windowsTerminalBuild?: boolean }>("native_status")])
      .then(([initial, native]) => {
        if (disposed) return;
        setSetup(initial); setWorkspace(initial.preferences.workspace); setProfiles(initial.profiles); setBuilt(native.built);
        const options = initial.preferences.projects.find(project => sameWorkspace(project.workspace, initial.preferences.workspace))?.options;
        setToolsEnabled(options?.tools_enabled ?? true); setWorkersEnabled(options?.workers_enabled ?? false); setBrowserOrigins(options?.browser_origins.join(" ") ?? "*");
        setTerminalPlatformSupported(native.windowsTerminalBuild === true);
        const selected = initial.preferences.active_model;
        const configured = initial.profiles.some(model => model.id === selected);
        setProfile(configured ? selected : "");
        setStatus(configured ? "Ready" : "Choose a model in Settings to get started");
      }).catch(reason => { if (!disposed) setError(String(reason)); });
    return () => { disposed = true; void clientRef.current?.stop().catch(() => { /* App exit also owns native cleanup. */ }); };
  }, []);
  useEffect(() => {
    const pane = bottom.current?.parentElement;
    if (!pane) return;
    const force = stickRef.current;
    if ((force || followRef.current) && scrollFrameRef.current === null) {
      scrollFrameRef.current = requestAnimationFrame(() => {
        scrollFrameRef.current = null;
        pane.scrollTop = pane.scrollHeight;      // only this pane moves; never the window
        if (force && items.length) stickRef.current = false;
      });
    }
  }, [items, busy, approvals.length]);

  const connectNow = async () => {
    if (lifecycleRef.current || busyRef.current || loadingThreadRef.current || reviewBusyRef.current) return null;
    if (!workspace || !profile || built !== true) return null;
    const restoreId = restoreThreadRef.current || threadRef.current;
    lifecycleRef.current = true;
    setError(""); setConnecting(true); setStatus("Preparing project…");
    let client: NativeRpc | null = null;
    try {
      // Dispose the crashed client's listener and generation before reconnect.
      // A new process must load a saved conversation through thread/resume;
      // it cannot reuse a thread ID that was only loaded in the old process.
      await clientRef.current?.stop();
      threadRef.current = ""; setThreadId(""); setTurnId("");
      activeTurnRef.current = ""; busyRef.current = false;
      setItems([]); setWorkers([]); setApprovals([]); setUncertain(false); setBusy(false); setRuns({}); turnSnapshots.current.clear();
      client = new NativeRpc(receive);
      clientRef.current = client;
      await client.connect(workspace, profile, toolsEnabled, workersEnabled, browserOrigins.split(/\s+/).filter(Boolean));
      setConnected(true); setStatus("Ready");
      startedOptions.current = optionsKey(toolsEnabled, workersEnabled, browserOrigins);
      const listing = client.request<{ data: Thread[]; nextCursor?: string | null }>("thread/list", threadListOptions(workspace, chatSort, showArchived));
      if (!restoreId) {
        // First connection: the message box is usable now. Reading the list of earlier chats can take seconds for someone with many
        // (it is the engine reading every saved chat), so the list fills in when it arrives instead of holding the Send button back.
        void listing.then(list => {
          if (client !== clientRef.current) return;
          setThreads(current => [...current.filter(thread => !list.data.some(known => known.id === thread.id)), ...list.data]);
          setNextCursor(list.nextCursor ?? null);
        }).catch(reason => { if (client === clientRef.current) setError(String(reason)); });
        return client;
      }
      const list = await listing;
      setThreads(list.data); setNextCursor(list.nextCursor ?? null);
      if (restoreId) {
        restoreThreadRef.current = restoreId;
        if (!await loadThread(client, restoreId)) return null;
      }
      return client;
    } catch (reason) {
      setConnected(false); setError(String(reason));
      try { await client?.stop(); }
      catch (cleanup) { setError(`${String(reason)}. Native cleanup is unconfirmed: ${String(cleanup)}. Reconnect to retry cleanup.`); }
      setStatus("Project setup needs attention");
      return null;
    }
    finally { lifecycleRef.current = false; setConnecting(false); }
  };
  /** One connection at a time: a caller that arrives while the engine is still starting (the first message typed during the
   * start) waits for that connection instead of being turned away, so the Send button works the moment the window opens. */
  const connectPromiseRef = useRef<Promise<NativeRpc | null> | null>(null);
  const [waitingToSend, setWaitingToSend] = useState(false);
  const connect = (): Promise<NativeRpc | null> => {
    if (connectPromiseRef.current) return connectPromiseRef.current;
    const attempt = connectNow().finally(() => { connectPromiseRef.current = null; });
    connectPromiseRef.current = attempt;
    return attempt;
  };
  const startTerminal = async () => {
    if (!terminalPlatformSupported) return;
    const client = clientRef.current;
    if (!connected || !client?.generation || (terminalSession && ["starting", "running", "stopping"].includes(terminalSession.status))) return;
    const processId = `smara-terminal-${crypto.randomUUID()}`;
    terminalIdRef.current = processId;
    terminalDecoderRef.current = new TextDecoder();
    setTerminalSession({ id: processId, status: "starting", output: "", truncated: false });
    try {
      const readiness = await client.request<{ status?: string }>("windowsSandbox/readiness", {});
      if (client !== clientRef.current || client.generation === "") throw new Error("The native runtime disconnected before the shell could start.");
      if (readiness.status !== "ready") throw new Error(`Windows sandbox is ${readiness.status ?? "unavailable"}. Configure the native Windows sandbox before starting an interactive shell.`);
      const running = client.request<{ exitCode?: number }>("command/exec", terminalExecParams(workspace, processId), null);
      setTerminalSession(current => current?.id === processId ? { ...current, status: "running" } : current);
      void running.then(result => {
        const tail = terminalDecoderRef.current ? decodeTerminalOutput("", terminalDecoderRef.current, false) : "";
        terminalDecoderRef.current = null;
        setTerminalSession(current => current?.id === processId
          ? { ...appendTerminalOutput(current, tail), status: "exited", exitCode: result.exitCode ?? 0 }
          : current);
      }).catch(reason => {
        terminalDecoderRef.current = null;
        setTerminalSession(current => current?.id === processId
          ? { ...current, status: client.generation ? "failed" : "stopped", error: terminalError(reason) }
          : current);
      });
    } catch (reason) {
      terminalDecoderRef.current = null;
      setTerminalSession(current => current?.id === processId ? { ...current, status: "failed", error: terminalError(reason) } : current);
    }
  };
  const writeTerminal = async (value: string) => {
    const client = clientRef.current;
    const processId = terminalIdRef.current;
    if (!client || !processId || !terminalSession || terminalSession.status !== "running") return;
    try { await client.request("command/exec/write", { processId, deltaBase64: encodeTerminalInput(value) }); }
    catch (reason) { setTerminalSession(current => current?.id === processId ? { ...current, error: String(reason) } : current); }
  };
  const interruptTerminal = () => { void writeTerminal("\u0003"); };
  const stopTerminal = async () => {
    const client = clientRef.current;
    const processId = terminalIdRef.current;
    if (!client || !processId || terminalSession?.status !== "running") return;
    setTerminalSession(current => current?.id === processId ? { ...current, status: "stopping" } : current);
    try { await client.request("command/exec/terminate", { processId }); }
    catch (reason) { setTerminalSession(current => current?.id === processId ? { ...current, status: "failed", error: String(reason) } : current); }
  };
  const resizeTerminal = (cols: number, rows: number) => {
    const client = clientRef.current;
    const processId = terminalIdRef.current;
    if (!client || !processId || terminalSession?.status !== "running") return;
    void client.request("command/exec/resize", { processId, size: { cols, rows } }).catch(() => {});
  };
  // The first page Smara opens in a chat brings up the Browser pane, if nothing else is open there. Closed by the owner, it stays closed.
  const pagesHere = pagesOpened(items);
  const paneShownFor = useRef("");
  useEffect(() => {
    if (!pagesHere || !busy || !threadId || paneShownFor.current === threadId) return;
    paneShownFor.current = threadId;
    setPanel(current => current ?? "browser");
  }, [pagesHere, busy, threadId]);
  const terminalActive = !!terminalSession && ["starting", "running", "stopping"].includes(terminalSession.status);
  // The engine runs five helper programs for every chat it has loaded. Letting go of the chat the owner leaves lets it
  // close them once that chat has been idle for a while; opening the chat again starts them again.
  const releaseChat = (client: NativeRpc, id: string) => {
    if (busyRef.current || runsRef.current[id]?.busy || !nothingRunning(items, workers.some(workerOutstanding), approvals.length)) return;
    const askedForBrowser = handoffsAsked(items);
    void (async () => {
      // Closing the helpers would also close a browser that still waits for the owner to sign in.
      if (askedForBrowser && waitingBrowsers(await invoke<BrowserSessions>("native_manage", { request: { operation: "browser_control", action: "status", workspace } })).length) return;
      // Never let go of a chat the owner has come back to in the meantime.
      if (client !== clientRef.current || threadRef.current === id || openingRef.current === id) return;
      await client.request("thread/unsubscribe", { threadId: id });
    })().catch(() => { /* The chat stays loaded; nothing is lost. */ });
  };
  const loadThread = async (client: NativeRpc, id: string) => {
    const generation = client.generation;
    let neverStarted = false;
    openingRef.current = id;
    loadingThreadRef.current = true; setLoadingThread(true); setError(""); setStatus("Loading saved conversation…");
    try {
      const saved = await client.request<{ thread: { cwd: string } }>("thread/read", { threadId: id });
      if (!sameWorkspace(saved.thread.cwd, workspace)) throw new Error("This conversation belongs to another project. Open that project to resume it.");
      const response = await whileClosing(async () => client.request<{ thread: { id: string; turns: NativeTurn[] } }>("thread/resume", { threadId: id, model: profiles.find(model => model.id === profile)?.model, modelProvider: "smara_chat_adapter", approvalPolicy: "on-request", config: await freshChatConfig(agentOfChatId(id)) }));
      if (client !== clientRef.current || client.generation !== generation) return false;
      const left = threadRef.current;
      // Opening a different chat swaps the unsent text; reconnecting to the same chat (a model change) keeps it.
      if (restoreThreadRef.current !== id) { draftsRef.current[left || "new"] = draft; setDraft(draftsRef.current[id] ?? ""); }
      threadRef.current = id; setThreadId(id); setItems([]); stickRef.current = true;
      setRuns(current => opened(current, id));
      if (left && left !== id) releaseChat(client, left);
      setTurnDiff(""); setReviewNotice("");
      restoreThreadRef.current = "";
      setItems((response.thread.turns ?? []).flatMap(turn => turn.items.map(displayItem)));
      setWorkers((response.thread.turns ?? []).flatMap(turn => turn.items).reduce(mergeWorkers, [] as WorkerView[]));
      previousTurn.current = response.thread.turns.at(-1)?.id ?? "";
      const active = activeTurn(response.thread.turns ?? []);
      const latest = response.thread.turns.at(-1);
      setCanContinueTurn(!active && (latest?.status === "interrupted" || latest?.status === "failed"));
      activeTurnRef.current = active?.id ?? ""; busyRef.current = !!active;
      setBusy(!!active); setTurnId(active?.id ?? ""); setTurnStartedAt(active ? runsRef.current[id]?.since || Date.now() : null); setUncertain(false);
      setStatus(resumeStatus(response.thread.turns ?? []));
      if (!active && turnSnapshots.current.has(id)) void sealTurn(id);
      return true;
    } catch (reason) {
      if (client !== clientRef.current || client.generation !== generation) return false;
      // A chat the engine made but nothing was ever written in (a job that stopped before its first step) has nothing to
      // load: open a blank chat for this employee instead of showing the engine's message. The job itself still shows.
      if (neverWritten(reason)) { neverStarted = true; setStatus("Ready"); return true; }
      setStatus(""); setError(String(reason)); return false;
    }
    finally { openingRef.current = ""; loadingThreadRef.current = false; setLoadingThread(false); if (neverStarted) newConversation(); }
  };
  const selectThread = async (id: string) => {
    if (id === threadRef.current || lifecycleRef.current || loadingThreadRef.current || reviewBusyRef.current || !connected) return;
    await loadThread(clientRef.current!, id);
  };
  const openGoalConversation = async () => {
    const id = currentGoal?.spec?.origin_thread_id;
    if (!id) return;
    const client = connected ? clientRef.current : await connect();
    if (client) await loadThread(client, id);
  };
  const send = async (overrideText?: string, spoken = false) => {
    const textToSend = overrideText ?? draft;
    const ownWords = overrideText === undefined || spoken;        // the message box or Talk: the owner's own words
    if (threadRef.current) lastSentRef.current[threadRef.current] = Date.now() / 1000;
    // Pictures belong to the message the owner is writing, never to a button that sends its own words.
    const added = overrideText === undefined ? [...pictures] : [];
    const words = textToSend.trim() ? textToSend : added.length ? PICTURE_ONLY_TEXT : "";
    if (/^\/new\s*$/i.test(textToSend.trim())) {
      setDraft(""); newConversation(); return;
    }
    if (/^\/help\s*$/i.test(textToSend.trim())) {
      setItems(current => [...current, { id: `local-help-${crypto.randomUUID()}`, kind: "assistant",
        text: "Available commands:\n- `/goal <outcome>` — run bounded background cycles and review the result here.\n- `/new` — start a fresh chat.\n- `/help` — show this list." }]);
      setDraft(""); setError(""); return;
    }
    if (guiding && overrideText === undefined && textToSend.trim() && !textToSend.trim().startsWith("/")) {
      if (added.length) { setError("A running task cannot take pictures yet. Remove them, or send them after it finishes."); return; }
      await noteOwnerWords(`job:${shownTask!.id}`, textToSend);
      if (await goalAction("feedback", { id: shownTask!.id, text: textToSend.trim() })) { setDraft(""); setTaskRevision(value => value + 1); }
      return;
    }
    if (textToSend.trim().startsWith("/") && !/^\/goal(?:\s|$)/i.test(textToSend.trim())) {
      setError("Unknown command. Type / to choose a Smara command."); return;
    }
    if (/^\/goal(?:\s|$)/i.test(textToSend.trim())) {
      if (busyRef.current || lifecycleRef.current || loadingThreadRef.current || reviewBusyRef.current || mineApprovals.length || connecting || goalPending || built !== true) return;
      if (added.length) { setError("A background goal cannot take pictures yet. Send them as a normal message, or remove them."); return; }
      await startGoal(textToSend);
      return;
    }
    if (words && busyRef.current && activeTurnRef.current && !uncertain && !goalWorking && !goalPending && !lifecycleRef.current && !loadingThreadRef.current && !reviewBusyRef.current && !mineApprovals.length && threadRef.current) {
      // The agent is mid-task: hand the new message to the running turn. It
      // reads it at its next step, so the owner can steer without stopping it.
      const files = [...contextFiles], id = threadRef.current, expected = activeTurnRef.current;
      try {
        if (ownWords) await noteOwnerWords(id, words);
        await clientRef.current!.request("turn/steer", { threadId: id, expectedTurnId: expected, input: await messageInput(words, files, added) });
        stickRef.current = true;
        setDraft(current => current === textToSend ? "" : current);
        dropPictures(added);
        const sent = new Set(files.map(file => file.path));
        setContextFiles(current => current.filter(file => !sent.has(file.path)));
        setError("");
        // The runtime normally echoes the message; show it ourselves if it does not.
        window.setTimeout(() => setItems(current => current.some(item => item.kind === "user" && item.text.includes(words.trim())) ? current : [...current, { id: `steer-${crypto.randomUUID()}`, kind: "user", text: words.trim(), ...(added.length ? { pictures: added.map(picture => ({ url: picture.dataUrl })) } : {}) }]), 1500);
      } catch (reason) { setError(`Could not add that to the running task: ${String(reason)}`); }
      return;
    }
    if (!words || goalWorking || goalPending || waitingToSend || workers.some(workerOutstanding) || busyRef.current || (lifecycleRef.current && !connectPromiseRef.current) || (loadingThreadRef.current && !connectPromiseRef.current) || reviewBusyRef.current || mineApprovals.length || !profile || built !== true) return;
    // Without a project folder no chat can start: say so, rather than leave Send doing nothing.
    if (!workspace) { setError("Smara has no folder to work in yet. Choose one under Project in the sidebar, then send again."); return; }
    const filesToSend = [...contextFiles];
    if (!connected) {
      // Still starting (or not started): wait for the connection, then send.
      setWaitingToSend(true);
      try { if (!await connect()) return; } finally { setWaitingToSend(false); }
    }
    // A failed history restoration must never turn a reply into a new chat.
    if (restoreThreadRef.current || busyRef.current) return;
    busyRef.current = true; stickRef.current = true;          // what was just sent is shown, wherever the chat was scrolled
    setError(""); setBusy(true); submitted.current = words; submittedFiles.current = filesToSend; submittedPictures.current = added;
    try {
      let id = threadRef.current;
      if (!id) {
        const result = await clientRef.current!.request<{ thread: Thread }>("thread/start", { cwd: workspace, approvalPolicy: "on-request", developerInstructions: newChatInstructions(), config: await newChatConfig() });
        id = result.thread.id; threadRef.current = id; setThreadId(id); assignChat(id);
        setThreads(current => [result.thread, ...current]);
      }
      // Saved before the snapshot below, so undoing a turn never takes the owner's own pictures away.
      // A saved skill that fits the request is chosen here, by code, and handed to the model with the message.
      let skillBlock = "";
      matchedSkillRef.current = null;
      if (!words.startsWith("Save how you did this") && !words.startsWith("Continue from where you left off")) {
        const agentId = roster.assignments[id] || activeAgentId;
        try {
          const found = await invoke<{ match: { name: string; block: string } | null }>("native_manage", { request: { operation: "agents", action: "skills_match", agent_id: agentId, text: words } });
          if (found.match) { skillBlock = found.match.block; matchedSkillRef.current = { agent: agentId, name: found.match.name }; }
        } catch { /* a skill is a help, never a reason to hold back the message */ }
      }
      const input = await messageInput(words, filesToSend, added, skillBlock);
      setTurnDiff(""); setReviewNotice("");
      // Capture before acceptance, locally only. A non-Git workspace or an
      // unavailable snapshot must not prevent ordinary conversation.
      if (noUndoRef.current.has(workspace)) turnSnapshots.current.delete(id);
      else try {
        const baseline = await reviewRequest<{ snapshot: string; excluded: number }>(workspace, "capture", { thread_id: id });
        if (typeof baseline.snapshot === "string") {
          turnSnapshots.current.set(id, { id: baseline.snapshot, workspace, thread: id });
          if (baseline.excluded) setReviewNotice(`${baseline.excluded} unsupported files are excluded from turn Undo.`);
        }
      } catch (reason) {
        turnSnapshots.current.delete(id);
        if (/registered Git repository|not a git repository/i.test(String(reason))) noUndoRef.current.add(workspace);
        else setReviewNotice(`Turn Undo unavailable: ${String(reason)}`);
      }
      // Keep the draft until native confirms acceptance. A timeout is not
      // permission to repeat a potentially accepted turn automatically.
      if (ownWords) await noteOwnerWords(id, words);
      await clientRef.current!.request("turn/start", { threadId: id, input, ...turnOverrides(modeRef.current) });
      accepted();
    } catch (reason) {
      setError(String(reason));
      if (reason instanceof RpcOutcomeUnknown) {
        if (submitted.current) { setUncertain(true); setStatus("Acceptance unknown — check status or recover chat before retrying. No automatic resend."); }
      } else { busyRef.current = false; setBusy(false); submitted.current = ""; submittedFiles.current = []; submittedPictures.current = []; turnSnapshots.current.delete(threadRef.current); }
    }
  };
  /** The one button an error offers: do the safe thing that most often fixes it. */
  const fixError = (kind: FixKind) => {
    setError("");
    if (kind === "settings") void toggleSettings("models");
    else if (kind === "signin") { void refreshSignIn(); setSettingsOpen(false); setPanel("hosted"); }
    else if (kind === "newchat") newConversation();
    else if (kind === "reconnect" || !connected) void recoverSession();
    else if (kind === "again") { if (draft.trim()) void send(); else if (canContinueTurn) void send("Continue from where you left off. First inspect the current state and completed tool results so you do not repeat actions."); }
  };
  const checkStatus = async () => {
    if (!threadRef.current) { setError("No confirmed conversation ID. Recover this chat; do not resend automatically."); return; }
    try {
      const result = await clientRef.current!.request<{ thread: { turns: NativeTurn[] } }>("thread/read", { threadId: threadRef.current, includeTurns: true });
      const turns = result.thread.turns ?? [];
      const current = activeTurn(turns);
      const latest = turns.at(-1);
      if (!current && (!latest || latest.id === previousTurn.current)) {
        setCanContinueTurn(!!latest && (latest.status === "interrupted" || latest.status === "failed"));
        setStatus("No new turn confirmed. Send stays locked; use Recover chat."); return;
      }
      accepted(); previousTurn.current = latest?.id ?? previousTurn.current;
      setCanContinueTurn(!current && (latest?.status === "interrupted" || latest?.status === "failed"));
      setItems(turns.flatMap(turn => turn.items.map(displayItem)));
      setWorkers(turns.flatMap(turn => turn.items).reduce(mergeWorkers, [] as WorkerView[]));
      setBusy(!!current); setTurnId(current?.id ?? "");
      busyRef.current = !!current; activeTurnRef.current = current?.id ?? "";
      setStatus(current ? "Working — native status confirmed" : latest?.status ?? "Ready");
      if (!current) void sealTurn();
    } catch (reason) { setError(String(reason)); }
  };
  const inspectWorker = async (id: string) => {
    const client = clientRef.current;
    if (!client || !connected || lifecycleRef.current) return;
    const generation = client.generation;
    const parent = threadRef.current;
    try {
      // Read only: never resume/relocate a worker into the parent's workspace.
      const result = await client.request<{ thread: { cwd: string; turns: NativeTurn[] } }>("thread/read", { threadId: id, includeTurns: true });
      if (client !== clientRef.current || client.generation !== generation || parent !== threadRef.current) return;
      const latest = result.thread.turns.at(-1);
      setWorkers(current => current.map(worker => worker.id === id ? { ...worker, cwd: result.thread.cwd, status: latest?.status ?? "no turn recorded" } : worker));
    } catch (reason) { setError(String(reason)); }
  };
  const slashMatch = /^\/([^\s]*)$/.exec(draft.trimStart());
  const slashOptions = slashMatch
    ? SLASH_COMMANDS.filter(item => item.command.slice(1).startsWith(slashMatch[1].toLowerCase()))
    : [];
  const chooseSlashCommand = (command: string) => {
    const value = `${command} `;
    setDraft(value); setError(""); setSlashSelection(0);
    requestAnimationFrame(() => {
      const input = composerRef.current;
      if (input) { input.focus(); input.setSelectionRange(value.length, value.length); }
    });
  };
  const decide = async (approval: Approval, allow: boolean, extras?: { pictures?: string[] }) => {
    try {
      if (allow && !approvalRelevant(approval)) throw new Error("Open the requesting conversation before approving; this chat does not own the request.");
      // The access card's tick: saved before the yes, so the very next look at the app may use the picture model.
      if (allow && extras?.pictures?.length) await invoke("native_manage", { request: { operation: "computer_control", action: "save_picture_apps", workspace, apps: extras.pictures, add: true } });
      await clientRef.current!.respond(approval.id, approvalResponse(approval.method, approval.params, allow));
      setApprovals(current => current.filter(item => item.id !== approval.id)); setStatus("Working");
    } catch (reason) { setError(String(reason)); }
  };
  const stopTurn = async () => {
    try { await clientRef.current!.request("turn/interrupt", { threadId, turnId }); }
    catch (reason) { setError(String(reason)); }
  };
  const answerQuestions = async (request: Approval, given: Record<string, string>) => {
    try {
      if (!approvalRelevant(request)) throw new Error("Open the requesting conversation before answering.");
      const questions = requestQuestions(request.params);
      if (!questions) throw new Error("Invalid native question; stop the turn without answering.");
      if (questions.some(question => !given[question.id]?.trim())) throw new Error("Answer each question before continuing");
      await clientRef.current!.respond(request.id, { answers: Object.fromEntries(questions.map(question => [question.id, { answers: [given[question.id].trim()] }])) });
      setApprovals(current => current.filter(item => item.id !== request.id));
      setStatus("Working");
    } catch (reason) { setError(String(reason)); }
  };
  /** The tool, worker and site options the live runtime was started with. Only a new start can change them. */
  const startedOptions = useRef("");
  const optionsKey = (tools: boolean, workers: boolean, origins: string) => JSON.stringify([tools, workers, origins.split(/\s+/).filter(Boolean)]);
  const disconnect = async (preserveConversation = false, reason = "Updating project…") => {
    if (lifecycleRef.current) return false;
    restoreThreadRef.current = preserveConversation ? threadRef.current || restoreThreadRef.current : "";
    lifecycleRef.current = true; setConnecting(true); setStatus(reason);
    try {
      await clientRef.current?.stop(); setStatus("Ready");
      return true;
    } catch (reason) {
      setError(String(reason)); setStatus("Disconnect outcome unknown; reconnect will recheck the native process");
      return false;
    }
    finally {
      setConnected(false); setBusy(false); setUncertain(false);
      busyRef.current = false; activeTurnRef.current = "";
      setApprovals([]); setTurnId(""); threadRef.current = ""; setRuns({}); turnSnapshots.current.clear();
      if (!preserveConversation) { setThreadId(""); setItems([]); setWorkers([]); }
      lifecycleRef.current = false; setConnecting(false);
    }
  };

  const stopWorkers = async () => {
    // Explicitly stop this chat's owning native runtime, not merely the parent
    // turn. An idle parent can still have live children awaiting results.
    if (await disconnect(true)) {
      setWorkers(current => current.map(worker => workerOutstanding(worker)
        ? { ...worker, status: "shutdown", activity: "Owning runtime stopped; inspect partial work before continuing" } : worker));
      setCanContinueTurn(true); setStatus("Workers stopped. Continue inspects saved work; no actions replayed.");
    } else { setUncertain(true); setStatus("Worker shutdown is unconfirmed. Recover chat before starting more work."); }
  };

  /** Reads whether this PC is signed in; when it is, memory through the account is switched on unless the owner turned it off. */
  const refreshSignIn = useCallback(async () => {
    try {
      const state = await invoke<{ signed_in: boolean }>("native_manage", { request: { operation: "hosted_login", action: "status" } });
      setSignedIn(!!state.signed_in);
      return !!state.signed_in;
    } catch { setSignedIn(false); return false; }
  }, []);
  // Someone with a model already set up does not wait for this check; someone new needs it for the sign-in page, so it runs at once.
  const signInChecked = useRef(false);
  useEffect(() => {
    if (!setup || signInChecked.current) return;
    signInChecked.current = true;
    const check = () => void refreshSignIn().then(on => {
      if (on) void nativeAccountMemory("default").then(() => nativeSettings()).then(value => { setSetup(value); setProfiles(value.profiles); }).catch(() => undefined);
    });
    if (setup.profiles.length) setTimeout(check, SETTLE_BEFORE_BACKGROUND_WORK_MS); else check();
  }, [setup, refreshSignIn]);
  /** Set by a new sign-in: the running engine still holds the old token, so it restarts (see the effect below). */
  const [restartForSignIn, setRestartForSignIn] = useState(false);
  /** After a sign-in: Smara's own model was installed and memory switched on by the engine; pick them up here. */
  const afterSignIn = useCallback(async (event?: "approved") => {
    if (!(await refreshSignIn())) return;
    if (event === "approved") setRestartForSignIn(true);
    try {
      const value = await nativeSettings();
      setSetup(value); setProfiles(value.profiles);
      const active = value.preferences.active_model;
      if (value.profiles.some(model => model.id === active)) { setProfile(active); setStatus("Ready"); }
    } catch { /* Settings shows the reason. */ }
  }, [refreshSignIn]);
  // Smara's own model signs in with the account's token, which the engine reads once when it starts. After a new sign-in
  // every message would still go out with the old, refused token, so the engine restarts once nothing is working
  // (a chat that is working is being refused anyway and stops soon). Not connected: the next start reads the new token.
  useEffect(() => {
    if (!restartForSignIn) return;
    const active = setup?.profiles.find(item => item.id === profile);
    if (!connected || !active || !isSmaraModel(active)) { setRestartForSignIn(false); return; }
    if (busyRef.current || lifecycleRef.current || settingsPendingRef.current || workingElsewhere(runsRef.current, threadRef.current).length) return;
    setRestartForSignIn(false);
    void (async () => { if (await disconnect(true, "Restarting Smara…")) await connect(); })();
  }, [restartForSignIn, connected, profile, setup, busy, runs]);
  const memoryRepaired = useRef(false);
  useEffect(() => {
    const memory = setup?.memory;
    if (!memoryShouldBeOn(memory) || memoryRepaired.current || !memory) return;
    memoryRepaired.current = true;
    void nativeSettings("save_memory", { secret: "", memory: { enabled: true, scope: memory.scope, user_id: memory.user_id } }).then(value => { setSetup(value); setProfiles(value.profiles); }).catch(() => { /* Settings → Memory shows the reason. */ });
  }, [setup?.memory?.configured, setup?.memory?.enabled]);
  const updateSetup = (value: NativeSetup) => {
    setSetup(value); setProfiles(value.profiles);
    if (value.agents) { setRoster(value.agents); setSelectedAgent(current => current || value.agents!.default); }
    const active = value.preferences.active_model;
    // A model the engine selected on its own (the only one saved) is the one to use: no dropdown step for a new person.
    if (!profile && value.profiles.some(model => model.id === active)) { setProfile(active); setStatus("Ready"); }
    else if (!value.profiles.some(model => model.id === profile)) setProfile("");
  };
  const newConversation = () => {
    if (lifecycleRef.current || loadingThreadRef.current || settingsPendingRef.current || reviewBusyRef.current || goalPending) return;
    const left = threadRef.current, client = clientRef.current;
    draftsRef.current[left || "new"] = draft; setDraft(draftsRef.current["new"] ?? "");
    // The chat that is left keeps working inside the engine; this window starts a blank one beside it.
    busyRef.current = false; activeTurnRef.current = ""; previousTurn.current = ""; setBusy(false); setTurnId(""); setTurnStartedAt(null); setUncertain(false); setStatus("Ready");
    setThreadId(""); threadRef.current = ""; restoreThreadRef.current = ""; setItems([]); stickRef.current = true; setWorkers([]); setCanContinueTurn(false); setEditingPrompt(false); setError(""); setSettingsOpen(false); setTurnDiff(""); setReviewNotice(""); setPreviewPath(null); setReviewRevision(value => value + 1);
    if (left && client && connected) releaseChat(client, left);
  };
  /** Anything that restarts the engine ends every chat that is working, so it waits until none is. */
  const othersWorkingNote = () => {
    const working = busyRef.current || workingElsewhere(runsRef.current, threadRef.current).length > 0;
    if (working) setError("A chat is still working, and this change restarts Smara, which would stop it. Let it finish, or stop it, then try again.");
    return working;
  };
  const switchProject = async (path: string, add = false) => {
    if (othersWorkingNote()) return;
    if (busyRef.current || lifecycleRef.current || loadingThreadRef.current || settingsPendingRef.current || reviewBusyRef.current || approvals.length || goalPending || workers.some(workerOutstanding)) return;
    if (connected && !await disconnect()) return;
    lifecycleRef.current = true; setConnecting(true); setError("");
    try {
      projectDrafts.current[workspace] = draft;
      projectContexts.current[workspace] = contextFiles;
      projectPictures.current[workspace] = pictures;
      const next = await nativeSettings(add ? "add_project" : "select_project", { workspace: path, label: projectName });
      updateSetup(next); setWorkspace(next.preferences.workspace); setThreads([]); setNextCursor(null); setItems([]); setWorkers([]);
      currentGoalRef.current = null; goalFingerprintRef.current = ""; setCurrentGoal(null); setGoalWorking(false); setGoalPollError("");
      restoreThreadRef.current = ""; threadRef.current = ""; setThreadId("");
      const options = next.preferences.projects.find(project => sameWorkspace(project.workspace, next.preferences.workspace))?.options;
      setToolsEnabled(options?.tools_enabled ?? true); setWorkersEnabled(options?.workers_enabled ?? false); setBrowserOrigins(options?.browser_origins.join(" ") ?? "*"); setDraft(projectDrafts.current[next.preferences.workspace] ?? "");
      setContextFiles(projectContexts.current[next.preferences.workspace] ?? []); setContextOpen(false);
      setPictures(projectPictures.current[next.preferences.workspace] ?? []);
      setAddingProject(false); setProjectPath(""); setProjectName(""); setSettingsOpen(false);
      setPanel(null); setTurnDiff(""); setReviewNotice(""); setPreviewPath(null);
      setStatus("Project selected");
    } catch (reason) { setError(String(reason)); }
    finally { lifecycleRef.current = false; setConnecting(false); }
  };
  const selectModel = async (id: string) => {
    if (id !== profile && othersWorkingNote()) return;
    if (busyRef.current || lifecycleRef.current || loadingThreadRef.current || settingsPendingRef.current || reviewBusyRef.current || approvals.length || goalPending || workers.some(workerOutstanding)) return;
    if (id === profile) return;
    if (connected && !await disconnect(true)) return;
    lifecycleRef.current = true; setConnecting(true); setError("");
    try { updateSetup(await nativeSettings("select_model", { id })); setProfile(id); }
    catch (reason) { setError(String(reason)); }
    finally { lifecycleRef.current = false; setConnecting(false); }
  };
  const project = setup?.preferences.projects.find(p => sameWorkspace(p.workspace, workspace));
  /** Opening another chat, a new chat, Settings or a team member is allowed while a chat works: each chat runs on its own.
   *  Only the short moments in which the window itself is changing chats hold it still. */
  const navigationLocked = connecting || loadingThread || settingsSaving || reviewBusy;
  /** What used to lock everything: kept for the panes that change files, settings or the model under a running chat. */
  const workLocked = navigationLocked || busy || goalPending || mineApprovals.length > 0 || workers.some(workerOutstanding);
  const waitingSet = waitingChats(approvals);
  /** The sidebar line of one employee: the strongest state among their chats. */
  const agentBadge = (agentId: string) => strongest(chatsForAgent(threads, roster, agentId).map(chat => badgeFor(chat.id, runs, waitingSet)));
  const shownTask = chatTask(teamGoals, { threadId, agentId: selectedAgent || roster.default, defaultAgent: roster.default, opened: openedTask, lastSent: lastSentRef.current[threadId] }, Date.now() / 1000);
  const waitingOnYou = needsYou(teamGoals.filter(goal => goal.id !== shownTask?.id), Date.now() / 1000, hiddenWaiting, id => agentById(roster, id || "")?.name || "Smara");
  // A job shown as waiting is not also shown as a passing "needs attention" note.
  const stoppedHere = !!threadId && lookStopped.includes(threadId);
  const lookNote = lookOnlyHidden ? "" : lookOnlyNote(mode, busy || stoppedHere, teamGoals.map(goal => goal.state));
  const finishedShown = finishedNotes.filter(note => note.tone !== "attention" || !waitingOnYou.some(item => item.goalId === note.goalId));
  const guiding = !!shownTask && !busy && takesGuidance(shownTask);
  const transcriptItems: Item[] = attributed([...earlier, ...items]).filter(item => !shownTask || (item.id !== `goal-user-${shownTask.id}` && item.id !== `goal-start-${shownTask.id}`));
  const windowed = visibleWindow(transcriptItems, visibleLimit);
  const offer = !mineApprovals.length && !goalWorking && !goalPending && !uncertain ? skillOffer(transcriptItems, busy) : null;
  const agentThreads = chatsForAgent(threads, roster, selectedAgent || roster.default);
  const currentAgent = agentById(roster, selectedAgent || roster.default);
  const askCard = mineApprovals[0] ? <NativeAskCard key={String(mineApprovals[0].id)} request={mineApprovals[0]} waiting={mineApprovals.length} relevant={approvalRelevant(mineApprovals[0])} agentName={currentAgent?.name ?? "Smara"} chat={items}
          onDecide={(allow, extras) => void decide(mineApprovals[0], allow, extras)} onAnswer={given => void answerQuestions(mineApprovals[0], given)}
          onOpenOwner={typeof mineApprovals[0].params.threadId === "string" && threads.some(thread => thread.id === mineApprovals[0].params.threadId) && mineApprovals[0].params.threadId !== threadId ? () => void selectThread(String(mineApprovals[0].params.threadId)) : undefined} /> : null;
  const avatarInitial = currentAgent?.id === MANAGER_ID ? "S" : currentAgent ? initials(currentAgent.name) : "S";
  const avatarTone = !currentAgent || currentAgent.id === MANAGER_ID ? "manager" : agentTone(currentAgent);
  const agentSearch = agentQuery.trim().toLowerCase();
  const teamSplit = splitRoster(roster);
  const shownAgents = agentSearch ? roster.roster.filter(agent => `${agent.name} ${agent.role}`.toLowerCase().includes(agentSearch)) : roster.roster;
  const activeProfile = setup?.profiles.find(item => item.id === profile);
  const advanced = showAdvanced(advancedChoice, profiles);
  const chooseAdvanced = (shown: boolean) => {
    setAdvancedChoice(shown); saveAdvanced(typeof window === "undefined" ? undefined : window.localStorage, shown);
    if (!shown && panel === "terminal" && !terminalActive) setPanel(null);
  };
  const hosted = hostedStatus(helper);
  const dropRef = useRef((_files: File[]) => {});
  dropRef.current = files => {
    if (settingsOpen) return;
    const found = files.filter(file => isPictureType(file.type));
    void addPictures(found);
    if (found.length < files.length) setError("Only pictures can be dropped here. For other files in your project, use Attach.");
  };
  useEffect(() => {
    const carriesFiles = (event: DragEvent) => Array.from(event.dataTransfer?.types ?? []).includes("Files");
    const over = (event: DragEvent) => { if (carriesFiles(event)) { event.preventDefault(); setDraggingFiles(true); } };
    const leave = (event: DragEvent) => { if (!event.relatedTarget) setDraggingFiles(false); };
    const drop = (event: DragEvent) => { if (carriesFiles(event)) { event.preventDefault(); setDraggingFiles(false); dropRef.current(Array.from(event.dataTransfer?.files ?? [])); } };
    window.addEventListener("dragover", over); window.addEventListener("dragleave", leave); window.addEventListener("drop", drop);
    return () => { window.removeEventListener("dragover", over); window.removeEventListener("dragleave", leave); window.removeEventListener("drop", drop); };
  }, []);
  // Stable callbacks, so memoised rows are not re-rendered just because the parent did.
  const copyRef = useRef(copyMessage); copyRef.current = copyMessage;
  const editRef = useRef(editMessage); editRef.current = editMessage;
  const stableCopy = useCallback((item: Item) => { void copyRef.current(item); }, []);
  const stableEdit = useCallback((text: string) => editRef.current(text), []);
  const stablePreview = useCallback((path: string) => setPreviewPath(path), []);
  const stableApprovals = useCallback(() => setPanel("inbox"), []);
  const toggleSettings = async (section: "models" | "memory" | "tools" | "browser" = "models") => {
    if (navigationLocked || lifecycleRef.current || settingsPendingRef.current) return;
    if (settingsOpen) { setSettingsOpen(false); return; }
    void refreshSignIn();   // the Models page says whether Smara's own model is ready, so it needs the current answer
    // Opening Settings no longer stops the chat runtime (that wait used to freeze the window). Only a change
    // that needs a restart stops it, and only at save time: see settingsCall.
    setSettingsTab(section); setSettingsOpen(true);
  };
  /** Settings saves run while the chat stays connected. A change to the running model or its key stops the runtime first. */
  useEffect(() => { refreshReportsRef.current(); }, [items, threadId]);
  useEffect(() => {
    const next = dueReports.notes[0];
    if (!next || dueReports.thread !== threadRef.current || threadId !== dueReports.thread || loadingThread || busy || busyRef.current || !connected
      || mineApprovals.length || waitingToSend || goalWorking || goalPending || !profile) return;
    markReported([next.goalId]);
    setDueReports(current => ({ ...current, notes: current.notes.filter(note => note.goalId !== next.goalId) }));
    setFinishedNotes(current => current.filter(old => old.goalId !== next.goalId));
    void send(reportBackText(next));
  }, [dueReports, threadId, loadingThread, busy, connected, mineApprovals.length, waitingToSend, goalWorking, goalPending, profile]);
  const settingsCall = async (operation: string, values: Record<string, unknown>) => {
    const active = setup?.profiles.find(item => item.id === profile);
    const running = connected && active ? { profileId: active.id, credentialName: active.credential_name } : null;
    if (runtimeRestartNeeded(operation, values, running)) {
      if (busyRef.current || workingElsewhere(runsRef.current, threadRef.current).length) throw new Error("A chat is still working, and this change restarts Smara, which would stop it. Let it finish, or stop it, then save again.");
      if (!await disconnect(true, "Restarting Smara…")) throw new Error("Could not stop the chat runtime, so this change was not saved. Try again.");
    }
    return nativeSettings(operation, values);
  };
  /** Closing Settings: if the tool, worker or site options differ from what the runtime started with, restart now.
   *  The chat accepts no input until the restart finishes, so the next message runs with what the panel shows. */
  const closeSettings = async () => {
    if (settingsPendingRef.current) return;
    setSettingsOpen(false);
    if (connected && startedOptions.current && optionsKey(toolsEnabled, workersEnabled, browserOrigins) !== startedOptions.current) {
      if (othersWorkingNote()) { setSettingsOpen(true); return; }
      if (await disconnect(true, "Restarting Smara…")) await connect();
    }
  };
  const goalInThisConversation = !!currentGoal && (currentGoal.spec?.origin_thread_id
    ? currentGoal.spec.origin_thread_id === threadId
    : (currentGoal.spec?.agent_id || roster.default) === activeAgentId);
  const goalInAnotherConversation = !!currentGoal?.spec?.origin_thread_id
    && currentGoal.spec?.origin_thread_id !== threadId
    && !["completed", "stopped"].includes(currentGoal.state);
  const recoverSession = async () => {
    if (lifecycleRef.current || loadingThreadRef.current) return;
    if (await disconnect(true)) await connect();
  };
  const refreshChats = async (sort: ChatSort = chatSort, archived = showArchived) => {
    const client = clientRef.current;
    if (!client || !connected) return;
    const generation = client.generation;
    setLoadingMore(true); setNextCursor(null);
    try {
      const list = await client.request<{ data: Thread[]; nextCursor?: string | null }>("thread/list", threadListOptions(workspace, sort, archived));
      if (client !== clientRef.current || client.generation !== generation) return;
      setThreads(list.data); setNextCursor(list.nextCursor ?? null); setThreadMenu("");
    } catch (reason) { setError(String(reason)); }
    finally { setLoadingMore(false); }
  };
  const loadOlder = async () => {
    const client = clientRef.current;
    if (!client || !connected || !nextCursor || loadingMore || navigationLocked) return;
    const generation = client.generation;
    setLoadingMore(true);
    try {
      const list = await client.request<{ data: Thread[]; nextCursor?: string | null }>("thread/list", threadListOptions(workspace, chatSort, showArchived, nextCursor));
      if (client !== clientRef.current || client.generation !== generation) return;
      setThreads(current => [...current, ...list.data.filter(thread => !current.some(t => t.id === thread.id))]);
      setNextCursor(list.nextCursor ?? null);
    } catch (reason) { setError(String(reason)); }
    finally { setLoadingMore(false); }
  };
  const archiveChat = async (thread: Thread, archived: boolean) => {
    const client = clientRef.current;
    if (!client || !connected || navigationLocked || threadActionBusy) return;
    if (runsRef.current[thread.id]?.busy) { setError("That chat is still working. Stop it first."); return; }
    setThreadActionBusy(thread.id);
    try {
      await client.request(archived ? "thread/unarchive" : "thread/archive", { threadId: thread.id });
      if (threadRef.current === thread.id) newConversation();
      setThreads(current => current.filter(item => item.id !== thread.id));
      setThreadMenu("");
      await refreshChats();
    } catch (reason) { setError(String(reason)); }
    finally { setThreadActionBusy(""); }
  };
  /** Settings > Archived chats: list, restore and delete through the running runtime. */
  const archivedActions = useMemo<ArchivedActions | undefined>(() => connected && workspace ? {
    list: async () => (await clientRef.current!.request<{ data: Thread[] }>("thread/list", threadListOptions(workspace, "recent", true))).data,
    restore: async chat => { await clientRef.current!.request("thread/unarchive", { threadId: chat.id }); await refreshChats(chatSort, false); },
    remove: async chat => { await clientRef.current!.request("thread/delete", { threadId: chat.id }); },
    agentOf: chatId => agentById(roster, roster.assignments[chatId] ?? roster.default)?.name ?? "",
  } : undefined, [connected, workspace, roster]);
  const deleteChat = async (thread: Thread) => {
    const client = clientRef.current;
    if (!client || !connected || navigationLocked || threadActionBusy) return;
    if (runsRef.current[thread.id]?.busy) { setError("That chat is still working. Stop it first."); return; }
    const confirmed = window.confirm(`Permanently delete “${threadLabel(thread)}” and its spawned agent conversations? This cannot be undone.`);
    if (!confirmed) return;
    setThreadActionBusy(thread.id);
    try {
      await client.request("thread/delete", { threadId: thread.id });
      if (threadRef.current === thread.id) newConversation();
      setThreads(current => current.filter(item => item.id !== thread.id));
      setThreadMenu("");
      await refreshChats();
    } catch (reason) { setError(String(reason)); }
    finally { setThreadActionBusy(""); }
  };
  const renameChat = async (thread: Thread) => {
    const client = clientRef.current;
    if (!client || !connected || navigationLocked || threadActionBusy) return;
    const name = window.prompt("Conversation name", thread.name || thread.preview || "");
    if (name === null || !name.trim()) return;
    setThreadActionBusy(thread.id);
    try {
      await client.request("thread/name/set", { threadId: thread.id, name: name.trim().slice(0, 120) });
      setThreads(current => current.map(item => item.id === thread.id ? { ...item, name: name.trim().slice(0, 120) } : item));
      // A rename in the open conversation leaves a quiet line in the chat, like a chat app's system message.
      if (thread.id === threadId) setItems(current => [...current, { id: `renamed-${Date.now()}`, kind: "separator", text: `Renamed to ${name.trim().slice(0, 120)}` }]);
      setThreadMenu("");
    } catch (reason) { setError(String(reason)); }
    finally { setThreadActionBusy(""); }
  };
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if ((!event.ctrlKey && !event.metaKey) || event.altKey || navigationLocked) return;
      if (event.key.toLowerCase() === "n") { event.preventDefault(); newConversation(); }
      if (event.key === ",") { event.preventDefault(); void toggleSettings(); }
    };
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [navigationLocked, settingsOpen, connected]);
  useEffect(() => {
    // Closing Settings must not restart a runtime that is already connected: closeSettings restarts it only when
    // the tool, worker or site options changed. Connect here only when nothing is connected yet.
    if (built === true && workspace && profile && !settingsOpen && !connected) void connect();
    // Context changes prepare a new transport, not a turn. Crashes/timeouts do
    // not trigger a retry loop or automatically repeat user work.
  }, [built, workspace, profile, settingsOpen]);
  // Someone new (not signed in, no model of their own yet) starts on the sign-in page, not an empty chat that cannot answer.
  if (signedIn === false && setup && !setup.profiles.length && !ownKeyChosen) {
    return <WelcomeSignIn onSignedIn={() => void afterSignIn()} onOwnKey={() => { setOwnKeyChosen(true); setSettingsTab("models"); setSettingsOpen(true); }} />;
  }
  return <div className="native-app">
    <div className={`native-layout${settingsOpen ? " settings-mode" : ""}${railOpen ? "" : " rail-closed"}`}><aside>
      <div className="sidebar-top">
        <button className="new-chat" disabled={navigationLocked} onClick={() => { newConversation(); if (window.innerWidth <= 860) setRailOpen(false); }}>New chat</button>
        {(roster.roster.length > 8 || !!agentQuery) && <input className="agent-search" type="search" aria-label="Search agents" placeholder="Search your team" value={agentQuery} onChange={event => setAgentQuery(event.target.value)} />}
      </div>
      <nav className="team-list" aria-label="Smara and your team">
        {[teamSplit.manager, ...teamSplit.employees].filter((agent): agent is AgentRecord => !!agent)
          .filter(agent => !agentSearch || `${agent.name} ${agent.role}`.toLowerCase().includes(agentSearch))
          .map(agent => {
          const latest = chatsNewestFirst(threads, roster, agent.id)[0];
          const selected = agent.id === activeAgentId;
          const manager = agent.id === MANAGER_ID;
          const badge = agentBadge(agent.id);
          const state: { tone: "needs" | "working" | "idle" | "done"; text: string } = badge === "needs-you" ? { tone: "needs", text: badgeText(badge) }
            : selected && busy ? { tone: "working", text: "Replying…" }
            : badge === "working" ? { tone: "working", text: badgeText(badge) }
            : badge === "done" || badge === "failed" ? { tone: "done", text: badgeText(badge) }
            : memberStatus(agent.id, teamGoals, latest ? threadLabel(latest) : "", manager ? "Ready" : agent.role);
          const fresh = freshIds.includes(agent.id);
          return <div className={`member${manager ? " member-manager" : ""}${fresh ? " member-new" : ""}`} key={agent.id}>
            <button className="member-open" aria-current={selected ? "true" : undefined} disabled={navigationLocked} onClick={() => { setFreshIds(current => current.filter(id => id !== agent.id)); openAgent(agent.id); if (window.innerWidth <= 860) setRailOpen(false); }}>
              <span className="member-avatar" data-tone={manager ? "manager" : agentTone(agent)} aria-hidden="true">{manager ? "S" : initials(agent.name)}</span>
              <span className="member-text">
                <span className="member-line"><span className="member-name">{agent.name}</span>{fresh && <span className="member-fresh">New</span>}</span>
                <span className="member-status" data-tone={state.tone}>{state.tone !== "idle" && <i aria-hidden="true" />}{state.text}</span>
              </span>
            </button>
            <button className="text-button member-edit" aria-label={`Edit ${agent.name}`} disabled={navigationLocked} onClick={() => editAgent(agent)}>Edit</button>
            {manager && <div className="team-heading"><span>Team</span><button className="text-button" disabled={navigationLocked} title="Ready-made employees with their job, rules and tools" onClick={() => { setSettingsOpen(false); setJobOpen(false); setPanel("hire"); }}>+ Hire</button></div>}
          </div>;
        })}
        {!roster.roster.length && <p className="sidebar-empty">Your team appears here once Smara is ready.</p>}
        {!!agentSearch && !roster.roster.some(agent => `${agent.name} ${agent.role}`.toLowerCase().includes(agentSearch)) && <p className="sidebar-empty">No one matches "{agentQuery.trim()}".</p>}
      </nav>
      <div className="sidebar-footer">
        <button className="text-button" aria-expanded={projectOpen} onClick={() => setProjectOpen(!projectOpen)}>Project: {project?.label || "None"}</button>
        {projectOpen && <div className="project-list">
          <button className="text-button" disabled={navigationLocked} onClick={() => setAddingProject(!addingProject)}>Add project</button>
          {setup?.preferences.projects.map(p => <button className={`project-button ${sameWorkspace(p.workspace, workspace) ? "selected" : ""}`} key={p.workspace} title={p.workspace} disabled={navigationLocked} onClick={() => { if (!sameWorkspace(p.workspace, workspace)) void switchProject(p.workspace); else setSettingsOpen(false); }}>{p.label}</button>)}
          {(!setup?.preferences.projects.length || addingProject) && <form className="project-form" onSubmit={event => { event.preventDefault(); void switchProject(projectPath, true); }}><label>Project name<input aria-label="Project name" value={projectName} disabled={navigationLocked} placeholder="Optional name" onChange={e => setProjectName(e.target.value)} /></label><label>Local folder<input aria-label="Project folder" required value={projectPath} disabled={navigationLocked} placeholder="C:\\path\\to\\your-project" onChange={e => setProjectPath(e.target.value)} /></label><small>Adding a folder makes it available as a project. Native sandboxing still applies.</small><button disabled={navigationLocked || !projectPath.trim()}>Add project</button></form>}
        </div>}
        <button className={`settings-button${settingsOpen ? " selected" : ""}`} disabled={navigationLocked} onClick={() => void toggleSettings()}>Settings</button>
      </div>
    </aside>{railOpen && <div className="rail-scrim" aria-hidden="true" onClick={() => setRailOpen(false)} />}<main>
      <UpdateBanner busy={workLocked || workingElsewhere(runs, threadId).length > 0} />
      <header className="native-topbar">
        {!settingsOpen && <button className="rail-toggle" aria-label={railOpen ? "Hide the team list" : "Show the team list"} aria-expanded={railOpen} title={railOpen ? "Hide the team list" : "Show the team list"} onClick={() => setRailOpen(value => !value)}><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><rect x="3.5" y="4.5" width="17" height="15" rx="3" /><path d="M9.5 4.5v15" /></svg></button>}
        <div className="topbar-title">
          {!settingsOpen && currentAgent && <span className="avatar sm" data-tone={avatarTone} aria-hidden="true">{avatarInitial}</span>}
          <strong title={settingsOpen ? "Settings" : currentAgent?.name}>{settingsOpen ? "Settings" : currentAgent?.name || "Smara"}</strong>
          {!settingsOpen && currentAgent?.role && currentAgent.id !== MANAGER_ID && <small>{currentAgent.role}</small>}
        </div>
        {!settingsOpen && <div className="topbar-status">
          <button className="hosted-status" data-tone={hosted.tone} aria-pressed={panel === "hosted"} aria-label={hosted.label} title={`${hosted.label}. Click for details.`} onClick={() => openPane("hosted")}><span className="status-dot" aria-hidden="true" /></button>
        </div>}
        {!settingsOpen && <div className="workspace-actions">
          <div className="tools-menu">
            <button className={panel ? "selected" : ""} aria-haspopup="menu" aria-expanded={morePanesOpen} onClick={() => setMorePanesOpen(!morePanesOpen)}>More{(approvals.length > 0 || inboxCount > 0) ? <span className="count-badge" aria-label={`${panel === "inbox" ? inboxCount : approvals.length} waiting for you`}>{panel === "inbox" ? inboxCount : approvals.length}</span> : turnDiff || terminalActive ? <span className="signal-dot" aria-hidden="true" /> : null}</button>
            {morePanesOpen && <div className="tools-menu-list" role="menu" onKeyDown={event => { if (event.key === "Escape") setMorePanesOpen(false); }}>
              <button role="menuitem" aria-pressed={panel === "inbox"} disabled={reviewBusy} onClick={() => { setMorePanesOpen(false); openPane("inbox"); }}>Approvals{(panel === "inbox" ? inboxCount : approvals.length) > 0 ? <span className="count-badge">{panel === "inbox" ? inboxCount : approvals.length}</span> : null}</button>
              <button role="menuitem" aria-pressed={panel === "board"} disabled={reviewBusy} onClick={() => { setMorePanesOpen(false); openPane("board"); }}>Task board</button>
              <button role="menuitem" aria-pressed={panel === "changes"} disabled={reviewBusy || !workspace} onClick={() => { setMorePanesOpen(false); setPanel(panel === "changes" ? null : "changes"); }}>Changes{turnDiff ? <span className="signal-dot" aria-hidden="true" /> : null}</button>
              {(advanced || terminalActive) && <button role="menuitem" aria-pressed={panel === "terminal"} disabled={reviewBusy || goalWorking} onClick={() => { setMorePanesOpen(false); setPanel(panel === "terminal" ? null : "terminal"); }}>Terminal{terminalActive ? <span className="signal-dot" aria-hidden="true" /> : null}</button>}
              {(["browser", "files"] as Pane[]).map(tab => <button key={tab} role="menuitem" disabled={reviewBusy || !workspace} onClick={() => { setMorePanesOpen(false); openPane(tab); }}>{({ browser: "Browser", files: "Files" } as Record<string, string>)[tab]}{panel === tab ? <small className="menu-current">open</small> : null}</button>)}
              <hr />
              {currentAgent && <button role="menuitem" aria-expanded={jobOpen} onClick={() => { setMorePanesOpen(false); setJobOpen(value => !value); }}>{currentAgent.id === MANAGER_ID ? "How Smara works" : "Job & rules"}</button>}
              <button role="menuitem" disabled={navigationLocked} onClick={() => { setMorePanesOpen(false); openPane("hire"); }}>Hire an employee</button>
              <button role="menuitem" disabled={navigationLocked || teamSplit.employees.length === 0} onClick={() => { setMorePanesOpen(false); openPane("teach"); }}>Teach a task</button>
              <button role="menuitem" aria-pressed={panel === "learned"} onClick={() => { setMorePanesOpen(false); openPane("learned"); }}>What Smara has learned</button>
              <button role="menuitem" aria-pressed={panel === "automations"} onClick={() => { setMorePanesOpen(false); openPane("automations"); }}>Automations</button>
              <button role="menuitem" aria-pressed={panel === "routines"} onClick={() => { setMorePanesOpen(false); openPane("routines"); }}>Client desk &amp; routines</button>
              <button role="menuitem" onClick={() => { setMorePanesOpen(false); openPane("hosted"); }}>{hosted.label}</button>
              {voiceAuto && <button role="menuitem" onClick={() => { saveVoiceAuto(window.localStorage, false); setVoiceAuto(false); setMorePanesOpen(false); }}>Ask before sending voice notes</button>}
              {currentThread && <>
                <hr />
                <button role="menuitem" disabled={!!threadActionBusy || navigationLocked} onClick={() => { setMorePanesOpen(false); void renameChat(currentThread); }}>Rename conversation</button>
                <button role="menuitem" disabled={!!threadActionBusy || navigationLocked} onClick={() => { setMorePanesOpen(false); void archiveChat(currentThread, false); }}>Archive conversation</button>
                <button role="menuitem" className="danger-action" disabled={!!threadActionBusy || navigationLocked} onClick={() => { setMorePanesOpen(false); void deleteChat(currentThread); }}>Delete conversation</button>
              </>}
            </div>}
          </div>
        </div>}
      </header>
      {setup?.computer?.enabled && <div className="native-warning" role="status">Smara may control your allowed apps for a limited time · Pause or Stop on the Smara bar at the top of the screen, or press Ctrl+Alt+Esc<button onClick={() => {
        void invoke("native_manage", { request: { operation: "computer_control", action: "stop", workspace } }).then(() => setSetup(current => current ? { ...current, computer: { enabled: false, expires: null } } : current)).catch(reason => setError(String(reason)));
      }}>Stop computer control</button></div>}
      {built === false && <div className="native-warning">Native runtime is missing. Build scripts/build-smara-native.ps1; no old-engine fallback is used.</div>}
      {error && (() => {
        const plain = plainError(error);
        const retryNow = !settingsOpen && !connected && (!busy || uncertain);
        return <div role="alert" className="native-error">{plain.text}
          {retryNow ? <button className="error-fix" disabled={connecting || loadingThread} onClick={() => void recoverSession()}>Retry setup</button>
            : plain.fix !== "none" && <button className="error-fix" disabled={connecting || loadingThread} onClick={() => fixError(plain.fix)}>{plain.fixLabel}</button>}
          <button aria-label="Dismiss error" onClick={() => setError("")}>Dismiss</button>
          {!!plain.details && plain.details !== plain.text && <details><summary>Details</summary>{plain.details}</details>}
        </div>;
      })()}
      {settingsOpen && setup ? <NativeSettings initialTab={settingsTab} archived={archivedActions} advanced={advanced} onAdvancedChange={chooseAdvanced} setup={setup} locked={connecting || loadingThread} call={settingsCall} onUpdate={updateSetup} onClose={() => void closeSettings()} onPendingChange={pending => { settingsPendingRef.current = pending; setSettingsSaving(pending); }} version={packageInfo.version} runtimeBuilt={built === true} toolsEnabled={toolsEnabled} workersEnabled={workersEnabled} browserOrigins={browserOrigins} onToolsChange={setToolsEnabled} onWorkersChange={setWorkersEnabled} onOriginsChange={setBrowserOrigins} onSignedIn={event => void afterSignIn(event)} signedOut={signedIn === false} /> : <>
      <div className={`native-work-area ${panel ? "with-panel" : ""} ${panel === "board" || panel === "inbox" || panel === "hosted" || panel === "teach" || panel === "learned" || panel === "hire" || panel === "routines" || panel === "automations" ? "with-board" : ""}`}>
      <div className="native-chat-area">
      {draggingFiles && <div className="drop-hint" role="status">Drop pictures to add them to your message</div>}
      {goalInAnotherConversation && <div className="goal-other-chat" role="status"><span><strong>Background goal {goalLabel(currentGoal!.state).toLowerCase()}</strong><small>Chat and project activity are paused while it works.</small></span><button disabled={connecting || loadingThread} onClick={() => void openGoalConversation()}>Open task chat</button></div>}
      {uncertain && <div className="native-warning"><button onClick={() => void checkStatus()}>Check response status</button><button disabled={connecting || loadingThread} onClick={() => void recoverSession()}>Recover chat</button> The request may have been accepted. Your message will not be resent automatically.</div>}
      {jobOpen && currentAgent && !settingsOpen && <JobPanel agent={currentAgent} team={roster.roster} onRoster={setRoster} onAutomations={() => { setJobOpen(false); setPanel("automations"); }} onEdit={() => { setJobOpen(false); editAgent(currentAgent); }} onClose={() => setJobOpen(false)} />}
      {agentDraft && <div className="agent-form-panel" role="dialog" aria-modal="true" aria-label={agentDraft.id ? "Edit employee" : "New employee"}><AgentForm draft={agentDraft} voices={roster.voices} problem={agentProblem} disabled={navigationLocked} onChange={patch => setAgentDraft(current => current ? { ...current, ...patch } : current)} onSubmit={() => void submitAgent()} onCancel={() => setAgentDraft(null)} /></div>}
        <div className="native-transcript" aria-live="off" onScroll={event => { const pane = event.currentTarget; followRef.current = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 80; }}>
        {!!workers.length && <section className="native-workers"><strong>Workers · {workers.filter(worker => worker.status === "completed").length}/{workers.length} complete · changes are not auto-merged</strong>{liveWorkers && <button disabled={connecting || loadingThread} title="Stops this chat's native runtime and all its workers; saved history is kept" onClick={() => void stopWorkers()}>Stop workers</button>}{workers.map(worker => <div key={worker.id}><code>{worker.id}</code> · {worker.status}{worker.activity && <span> · {worker.activity}{worker.lastActivityAt && ` · ${Math.max(0, Math.floor((activityClock - worker.lastActivityAt) / 1000))}s ago`}</span>} <button disabled={!connected || connecting || loadingThread} onClick={() => void inspectWorker(worker.id)}>Check status & checkout</button>{worker.cwd && <pre>{worker.cwd}</pre>}</div>)}</section>}
        {olderChats.length > 0 && earlierState !== "loaded" && <button className="text-button load-earlier" disabled={!connected || earlierState === "loading"} onClick={() => void loadEarlier()}>{earlierState === "loading" ? "Loading earlier conversations…" : `Show earlier conversations (${olderChats.length})`}</button>}
        {!transcriptItems.length && !shownTask && <EmptyChat agent={currentAgent} projectLabel={project?.label || "Smara"} hasModel={!!profile} modelsSaved={profiles.length > 0} connecting={connecting} onPick={pickStarter} />}
        {windowed.hidden > 0 && <button className="text-button show-earlier" onClick={() => setVisibleLimit(widenWindow)}>Show earlier ({windowed.hidden.toLocaleString()})</button>}
        {groupTranscript(windowed.visible).map(segment => segment.type === "item"
          ? <TranscriptItem key={segment.item.id} item={segment.item} busy={busy} copied={copiedItemId === segment.item.id} onCopy={stableCopy} onEdit={stableEdit} onPreviewFile={stablePreview} onShowApprovals={stableApprovals} workspace={workspace} agentInitial={avatarInitial} agentTone={avatarTone} agentVoice={currentAgent?.voice} />
          : <ToolGroup key={segment.key} items={segment.items} running={segment.running}>{item => <TranscriptItem item={item} busy={busy} copied={copiedItemId === item.id} onCopy={stableCopy} onEdit={stableEdit} onPreviewFile={stablePreview} onShowApprovals={stableApprovals} workspace={workspace} agentInitial={avatarInitial} agentTone={avatarTone} agentVoice={currentAgent?.voice} />}</ToolGroup>)}
        {offer && offer.key !== dismissedOffer && <div className="skill-offer" role="status">
          <span>That took {offer.steps} steps. Want Smara to remember how, so next time is faster?</span>
          <button className="primary" onClick={() => void send(SKILL_OFFER_MESSAGE)}>Save how I did this</button>
          <button className="text-button" onClick={() => setDismissedOffer(offer.key)}>Not now</button>
        </div>}
        {shownTask && <TaskChat key={shownTask.id} goalId={shownTask.id} agentName={currentAgent?.name ?? "Smara"} agentInitial={avatarInitial} agentTone={avatarTone} agentVoice={currentAgent?.voice} workspace={workspace}
          serviceRunning={goalServiceRunning || goalServiceStarting} revision={taskRevision}
          readTurns={connected ? async id => (await clientRef.current!.request<{ thread: { turns?: NativeTurn[] } }>("thread/read", { threadId: id, includeTurns: true })).thread.turns ?? [] : undefined}
          onStartService={() => void goalAction("start_service")} onChanged={() => void goalRequest<GoalList>("list", { workspace, with_phone: true }).then(applyGoalSnapshot).catch(() => {})}
          onPreviewFile={stablePreview} />}
        {(goalServiceError || goalPollError) && <div className="task-chat-note" role="status">{goalServiceError || goalPollError}</div>}
        {busy && turnStartedAt && <div className="working-line"><span className="avatar" data-tone={avatarTone} aria-hidden="true">{avatarInitial}</span><p role="status"><span className="thinking-text">{currentAgent?.name ?? "Smara"} · {waitingReason(items, mineApprovals.length, activityClock, lastNativeEventRef.current)}</span><small>{Math.max(0, Math.floor((activityClock - turnStartedAt) / 1000))}s</small></p></div>}
        <div ref={bottom} />
      </div>
      <footer>{foreignApprovals[0] && typeof foreignApprovals[0].params.threadId === "string" && <button type="button" className="elsewhere-ask" onClick={() => void selectThread(String(foreignApprovals[0].params.threadId))}>
          {(() => { const chat = threads.find(thread => thread.id === foreignApprovals[0].params.threadId); const who = chat ? agentById(roster, roster.assignments[chat.id] ?? roster.default)?.name ?? "Another chat" : "Another chat"; return `${who} needs your OK in another chat`; })()}<span>Open it</span></button>}<BrowserHandoff workspace={workspace} asked={handoffsAsked(items)} busy={busy} onShow={panel === "browser" ? undefined : () => setPanel("browser")} />{mineApprovals[0] ? askCard : talkOpen ? null
      : <form className="native-composer" onSubmit={event => { event.preventDefault(); void send(); }}>
        {!!contextFiles.length && <div className="composer-files">{contextFiles.map(file => <span key={file.path}><button type="button" title={file.path} onClick={() => setPreviewPath(file.path)}>{file.name}</button><button type="button" aria-label={`Remove ${file.name}`} disabled={workLocked} onClick={() => setContextFiles(current => current.filter(item => item.path !== file.path))}>Remove</button></span>)}</div>}
        {!!pictures.length && <div className="composer-pictures">{pictures.map(picture => <span key={picture.id}><img src={picture.dataUrl} alt={picture.name} title={picture.name} /><button type="button" aria-label={`Remove ${picture.name}`} title="Remove" onClick={() => dropPictures([picture])}>×</button></span>)}{!modelReadsPictures(activeProfile) && <small>This model reads text only. It may ask to send a picture elsewhere to read it.</small>}</div>}
        {lookNote && <div className="job-notes" role="status" aria-label="Look only"><div className="job-note" data-tone="attention"><span>{lookNote}</span>
          <button type="button" disabled={modePending} onClick={() => void (async () => {
            const goAhead = stoppedHere && !busyRef.current;
            await changeMode("normal");
            // The turn is over, so the stopped step will not wait for this tap: the owner's tap says go ahead, in words they see.
            if (goAhead && modeRef.current === "normal") await send("Auto is on now. Go ahead with what Look only stopped.");
          })()}>{stoppedHere && !busy ? "Switch to Auto and do it" : "Switch to Auto"}</button>
          <button type="button" aria-label="Dismiss" title="Hide" onClick={() => setLookOnlyHidden(true)}>×</button></div></div>}
        {dontAsk.note && mode !== "plan" && mode !== "full" && (dontAsk.key === threadId || dontAsk.key === `job:${shownTask?.id}`) && <div className="job-notes" role="status" aria-label="Not asking"><div className="job-note"><span>{dontAsk.note}</span>
          <button type="button" onClick={() => { const key = dontAsk.key; setDontAsk({ key: "", note: "" }); void invoke("native_manage", { request: { operation: "browser_control", action: "dont_ask_forget", thread_id: key } }).catch(() => undefined); }}>Ask me again</button></div></div>}
        {waitingOnYou.length > 0 && <div className="job-notes" role="status" aria-label="Waiting for you">{waitingOnYou.slice(0, 3).map(item => { const goal = teamGoals.find(entry => entry.id === item.goalId); return <div key={item.key} className="job-note" data-tone="attention"><span>{item.text}</span><button type="button" disabled={goalPending || !goal} onClick={() => { if (item.action === "open") openTask(goal!); else void goalAction(item.action, { id: item.goalId }); }}>{item.label}</button>{item.action !== "open" && goal && <button type="button" onClick={() => openTask(goal)}>View</button>}{goal?.state !== "awaiting_approval" && <button type="button" aria-label="Dismiss" onClick={() => hideWaiting(item.key)}>×</button>}</div>; })}{waitingOnYou.length > 3 && <button type="button" className="text-button" onClick={() => setPanel("board")}>{waitingOnYou.length - 3} more waiting for you</button>}</div>}
        {finishedShown.length > 0 && <div className="job-notes" role="status" aria-label="Finished jobs">{finishedShown.map(note => <div key={note.id} className="job-note" data-tone={note.tone}><span>{note.text}</span><button type="button" onClick={() => { const goal = teamGoals.find(item => item.id === note.goalId); if (goal) openTask(goal); else setPanel("board"); setFinishedNotes(current => current.filter(old => old.id !== note.id)); }}>{note.tone === "phone" ? "Open" : "View"}</button><button type="button" aria-label="Dismiss" onClick={() => setFinishedNotes(current => current.filter(old => old.id !== note.id))}>×</button></div>)}</div>}
        {editingPrompt && <div className="composer-edit-notice">Sending this edited text adds a follow-up; the original stays in chat history. <button type="button" onClick={() => { setEditingPrompt(false); setDraft(""); }}>Cancel edit</button></div>}
        {slashOptions.length > 0 && <div className="slash-command-menu" role="listbox" aria-label="Smara commands">{slashOptions.map((option, index) => <button type="button" role="option" aria-selected={index === slashSelection} key={option.command} onMouseDown={event => event.preventDefault()} onMouseEnter={() => setSlashSelection(index)} onClick={() => chooseSlashCommand(option.command)}><code>{option.command}</code><span><strong>{option.label}</strong><small>{option.description}</small></span><kbd>↵</kbd></button>)}</div>}
        <textarea ref={composerRef} aria-label="Message Smara" rows={2} placeholder={guiding ? "Add to this task; it is read at the next step" : `Message ${currentAgent?.name ?? "Smara"} (/ for commands)`} value={draft} onChange={event => { setDraft(event.target.value); setSlashSelection(0); event.target.style.height = "auto"; event.target.style.height = `${Math.min(event.target.scrollHeight, 260)}px`; }} onPaste={event => { const found = pastedPictures(event.clipboardData); if (found.length) { event.preventDefault(); void addPictures(found); } }} onKeyDown={event => {
          if (slashOptions.length && !event.shiftKey && !event.nativeEvent.isComposing) {
            if (event.key === "ArrowDown") { event.preventDefault(); setSlashSelection(value => (value + 1) % slashOptions.length); return; }
            if (event.key === "ArrowUp") { event.preventDefault(); setSlashSelection(value => (value + slashOptions.length - 1) % slashOptions.length); return; }
            if (event.key === "Escape") { event.preventDefault(); setDraft(""); return; }
            if (event.key === "Enter") { event.preventDefault(); chooseSlashCommand(slashOptions[slashSelection]?.command ?? slashOptions[0].command); return; }
          }
          if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); void send(); }
        }} />
        <div className="composer-toolbar"><div className="composer-context"><div className="plus-menu"><button type="button" className="plus-button" aria-haspopup="menu" aria-expanded={plusOpen} aria-label="Add to message" title="Add files or pictures" disabled={navigationLocked || !workspace} onClick={() => setPlusOpen(value => !value)}>+</button>
          {plusOpen && <div className="plus-menu-list" role="menu" onKeyDown={event => { if (event.key === "Escape") setPlusOpen(false); }}><button type="button" role="menuitem" aria-label="Add project files" title="Add project files" disabled={navigationLocked || !workspace} onClick={() => { setPlusOpen(false); setContextOpen(true); }}>Attach files</button><button type="button" role="menuitem" aria-label="Add pictures" title="Add pictures from this PC. You can also paste with Ctrl+V or drop them here." disabled={!workspace || pictures.length >= MAX_PICTURES} onClick={() => { setPlusOpen(false); pictureInputRef.current?.click(); }}>Add a picture</button><button type="button" role="menuitem" title="Show a browser job once, and an employee learns it" disabled={navigationLocked || teamSplit.employees.length === 0} onClick={() => { setPlusOpen(false); openPane("teach"); }}>Teach a task</button></div>}
          <input ref={pictureInputRef} type="file" accept={PICTURE_ACCEPT} multiple hidden onChange={event => { void addPictures(Array.from(event.target.files ?? [])); event.target.value = ""; }} /></div>
          <select className="mode-picker chip" aria-label="Mode" title={MODES.find(item => item.id === mode)?.note} value={mode} disabled={modePending} onChange={event => void changeMode(event.target.value as PermissionMode)}>{MODES.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select>
          {showModelPicker(advanced, profile, profiles) && <select className="chip" aria-label="Model" title="Choose a model" value={profile} disabled={workLocked} onChange={event => void selectModel(event.target.value)}><option value="" disabled>Choose model</option>{profiles.map(model => <option value={model.id} key={model.id}>{model.label}</option>)}</select>}
<small className="composer-note">{connecting ? "Preparing project…" : ""}</small></div><div className="composer-actions">
          {canContinueTurn && !busy && <button type="button" className="continue-button" disabled={goalWorking || connecting || loadingThread} title="Start a fresh turn in this conversation; previous tools will not replay" onClick={() => void send("Continue from where you left off. First inspect the current state and completed tool results so you do not repeat actions.")}>Continue</button>}
          {busy && <button className="stop-button" type="button" aria-label="Stop response" title="Stop response" disabled={reviewBusy || connecting || loadingThread || goalPending || !turnId} onClick={() => void stopTurn()}>Stop</button>}
          {(draft.trim() || pictures.length > 0) && <button className="primary" aria-label={busy ? "Send to the running task" : "Send message"} title={busy ? "Send now; the agent reads it at its next step" : "Send message"} type="submit" disabled={reviewBusy || waitingToSend || (loadingThread && !connecting) || goalPending || (guiding ? !draft.trim() : busy ? !turnId || uncertain || mineApprovals.length > 0 : workers.some(workerOutstanding) || (goalWorking && !/^\/goal(?:\s|$)/i.test(draft.trim())) || !profile || built !== true || (!draft.trim() && !pictures.length) || mineApprovals.length > 0)}>Send</button>}
          <button type="button" className="talk-button" title={profile ? "Talk with Smara: speak, and hear the answer. Hands-free." : "Talk needs an AI service first: sign in, or add one in Settings > Models."} disabled={navigationLocked || !profile || built !== true} onClick={() => setTalkOpen(true)}><svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M4 10v4M8 7v10M12 4v16M16 7v10M20 10v4" /></svg>Talk</button>
          <NativeVoice key={workspace + threadId} hidden={busy || !!draft.trim() || pictures.length > 0} disabled={navigationLocked || mineApprovals.length > 0}
            onTranscript={text => setDraft(current => current ? current + "\n" + text : text)} onAuto={setVoiceAuto} />
        </div></div>
      </form>}
      {/* Talk lives in the chat, as in other voice assistants: the whole conversation stays on screen above it, and its bar
          takes the message box's place. A card that asks for an OK shows above the bar, as it does when typing. */}
      {talkOpen && <NativeTalk key={workspace} agentName={currentAgent?.name ?? "Smara"} voice={currentAgent?.voice} items={items} busy={busy} asking={Boolean(mineApprovals[0])} approvalTitle={mineApprovals[0] ? askView(mineApprovals[0]).title : ""}
        onSend={text => void send(text, true)} onStop={() => void stopTurn()} onClose={() => setTalkOpen(false)} />}<div className="composer-status">{mineApprovals[0] && busy && <button type="button" className="text-button ask-stop" aria-label="Stop response" title="Stop this response without answering" disabled={!turnId} onClick={() => void stopTurn()}>Stop response</button>}<small role="status">{reviewBusy ? "Saving local review…" : waitingToSend ? "Sending as soon as Smara is ready…" : busy || uncertain || loadingThread || (status !== "Ready" && status !== "completed") ? status : ""}</small></div></footer>
      </div>
      {panel === "changes" && <NativeChanges key={workspace + threadId} workspace={workspace} threadId={threadId} locked={workLocked || terminalActive || goalWorking} revision={reviewRevision} notice={reviewNotice} onBusyChange={reviewPending} onPreviewFile={setPreviewPath} onClose={() => setPanel(null)} />}
      {panel === "browser" && <BrowserPane key={workspace} workspace={workspace} locked={workLocked} onClose={() => setPanel(null)} />}
      {panel === "inbox" && <NativeApprovals chatWaiting={approvals.length} onShowChat={() => setPanel(null)} onCount={setInboxCount} />}
      {panel === "board" && <NativeTaskBoard projects={setup?.preferences.projects ?? []} workspace={workspace} profile={profile} roster={roster} locked={workLocked} onOpen={openTask} onClose={() => setPanel(null)} />}
      {panel === "files" && <NativeFiles workspace={workspace} onPreview={setPreviewPath} />}
      {panel === "learned" && <LearnedPanel onClose={() => setPanel(null)} />}
      {panel === "routines" && <RoutinesPanel onClose={() => setPanel(null)} onHire={() => setPanel("hire")} />}
      {panel === "automations" && <AutomationsPanel roster={roster} workspace={workspace} onClose={() => setPanel(null)} onDesk={() => setPanel("routines")} onOpenAgent={openAgent} />}
      {panel === "hire" && <HirePanel roster={roster} locked={workLocked} onRoster={setRoster} onHired={(id, firstJob) => { setPanel(null); teachInChat(id, firstJob); }} onCustom={() => { setPanel(null); hireInChat(); }} onOpen={id => { setPanel(null); openAgent(id); }} onClose={() => setPanel(null)} />}
      {panel === "teach" && <TeachPanel employees={teamSplit.employees} current={currentAgent?.id} profile={profile} locked={workLocked} onChat={teachInChat} onBoard={() => openPane("board")} onClose={() => setPanel(null)} />}
      {panel === "hosted" && <HostedPanel snapshot={helper} locked={workLocked} onChange={event => { reloadHelper.current(); setTimeout(() => reloadHelper.current(), 2500); void afterSignIn(event); }} />}
      {panel === "terminal" && <NativeTerminal workspace={workspace} connected={connected} session={terminalSession} interactiveSupported={terminalPlatformSupported} onConnect={() => { void connect(); }} onStart={() => startTerminal()} onInput={value => { void writeTerminal(value); }} onInterrupt={interruptTerminal} onStop={() => { void stopTerminal(); }} onResize={resizeTerminal} onClear={() => setTerminalSession(current => current ? { ...current, output: "", truncated: false } : current)} onClose={() => setPanel(null)} />}
      </div>
      </>}
    </main></div>
    {previewPath && <NativeFilePreview workspace={workspace} path={previewPath} onClose={() => setPreviewPath(null)} />}
    {contextOpen && <NativeContextPicker workspace={workspace} files={contextFiles} onAttach={setContextFiles} onClose={() => setContextOpen(false)} />}
  </div>;
}
