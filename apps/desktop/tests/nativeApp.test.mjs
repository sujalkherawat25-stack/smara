// Synthetic React-hook/transport harness. Installed GUI acceptance is separate.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";

const contact = (f, name) => f.nodes().find(node => node.type === "button" && node.props.className === "member-open" && f.text(node).includes(name));
const openProjects = async (f) => { f.nodes().find(node => node.type === "button" && f.text(node).startsWith("Project:")).props.onClick(); await f.flush(); };

function fixture({ olderChats = [], startupFailure = false, unknownTurn = false, sandboxReady = true, terminalPlatformSupported = true, projectOptions, backgroundGoal = false, agentRoster, skillMatch = null, slowStart = false, hangList = false } = {}) {
  let releaseStart = () => {}; const startGate = slowStart ? new Promise(resolve => { releaseStart = resolve; }) : null;
  const slots = [], calls = [], goalCalls = [], modeCalls = [], manageCalls = [], effects = [], timers = new Set();
  let cursor = 0, dirty = true, tree, failResume = false, currentRpc, failMode = false;
  const setup = {
    preferences: { workspace: "C:/first", active_model: "one", projects: [{ workspace: "C:/first", label: "First" }, { workspace: "C:/second", label: "Second" }], search_provider: "tavily" },
    profiles: [{ id: "one", label: "Offline one", model: "offline-one" }, { id: "two", label: "Offline two", model: "offline-two" }], credentials: [], search: { configured: false },
  };
  if (projectOptions) setup.preferences.projects[0].options = projectOptions;
  // The executor always sends the four built-in agents; the harness defaults to two so tests can select between them.
  setup.agents = agentRoster ?? { roster: [
    { id: "kiran", name: "Kiran", role: "Accounts", icon: "", instructions: "", preset: true },
    { id: "rohan", name: "Rohan", role: "Dues", icon: "", instructions: "", preset: true },
  ], default: "kiran", assignments: {} };
  const goalRecord = backgroundGoal && typeof backgroundGoal === "object" ? backgroundGoal : backgroundGoal ? {
    id: "fixturegoal", state: "running", lease: "synthetic-active-goal", updated: Date.now() / 1000, cycles: 1, requests: 1, token_estimate: 100,
    detail: "Synthetic task is working", session_id: "synthetic-goal-session", spec: { objective: "Synthetic goal", success_criteria: "Evidence", workspace: "C:/first", profile_id: "one", sandbox: "workspace-write", max_cycles: 8, max_requests: 30, max_token_estimate: 500000 },
    checkpoint: {}, events: [], approvals: [],
  } : null;
  const hooks = {
    useState(initial) {
      const index = cursor++;
      if (!(index in slots)) slots[index] = typeof initial === "function" ? initial() : initial;
      return [slots[index], value => { const next = typeof value === "function" ? value(slots[index]) : value; if (!Object.is(next, slots[index])) { slots[index] = next; dirty = true; } }];
    },
    useRef(initial) { const index = cursor++; return slots[index] ??= { current: initial }; },
    // Callbacks and memo only matter for re-render cost; the harness re-runs the render, so identity is not needed here.
    useCallback(callback) { cursor++; return callback; },
    useMemo(factory) { cursor++; return factory(); },
    memo(component) { return component; },
    useEffect(effect, deps) {
      const index = cursor++, previous = slots[index];
      if (!previous || !deps || deps.some((value, i) => !Object.is(value, previous.deps[i]))) {
        slots[index] = { deps, cleanup: previous?.cleanup };
        effects.push(() => { previous?.cleanup?.(); slots[index].cleanup = effect(); });
      }
    },
  };
  const jsx = (type, props) => ({ type, props: props ?? {} });
  const evaluate = (path, require) => {
    const module = { exports: {} };
    const source = readFileSync(new URL(path, import.meta.url), "utf8");
    const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText;
    vm.runInNewContext(code, { module, exports: module.exports, require, console, requestAnimationFrame: callback => { callback(); return 0; }, setTimeout: callback => { timers.add(callback); return callback; }, clearTimeout: timer => timers.delete(timer), setInterval: callback => { timers.add(callback); return callback; }, clearInterval: timer => timers.delete(timer), crypto: { randomUUID: () => "fixture-terminal-id" }, TextEncoder, TextDecoder, Uint8Array, btoa, atob, window: { innerWidth: 1280, addEventListener() {}, removeEventListener() {} }, navigator: { clipboard: { writeText: async () => {} } } });
    return module.exports;
  };
  class RpcOutcomeUnknown extends Error {}
  class NativeRpc {
    generation = "";
    constructor(receive) { this.receive = receive; currentRpc = this; }
    async connect(workspace, profile, readers, workers, origins) {
      calls.push({ method: "connect", workspace, profile, readers, workers, origins: [...origins] });
      if (startupFailure) { startupFailure = false; throw new Error("Synthetic startup failure"); }
      if (startGate) await startGate;
      this.generation = String(calls.length);
    }
    async stop() { calls.push({ method: "stop" }); this.generation = ""; }
    async respond(id, result) { calls.push({ method: "respond", id, result }); }
    async request(method, params) {
      calls.push({ method, params: JSON.parse(JSON.stringify(params)) });
      const thread = { id: "saved", cwd: failResume ? "C:/wrong-project" : setup.preferences.workspace, turns: [{ id: "turn", status: "interrupted", items: [{ id: "user", type: "userMessage", content: [{ type: "text", text: "Synthetic saved question" }] }] }] };
      if (method === "thread/list" && hangList) return new Promise(() => {});    // an engine reading hundreds of saved chats
      if (method === "thread/list") return { data: [{ id: "saved", preview: "Saved chat", updatedAt: 2_000_000_000 }, ...olderChats] };
      if (method === "thread/read" || method === "thread/resume") return { thread };
      if (method === "thread/start") return { thread: { id: "new" } };
      if (method === "windowsSandbox/readiness") return { status: sandboxReady ? "ready" : "notConfigured" };
      if (method === "command/exec") return new Promise(() => {});
      if (method === "turn/start") {
        if (unknownTurn) throw new RpcOutcomeUnknown("Synthetic unknown outcome");
        this.receive({ method: "turn/started", params: { threadId: params.threadId, turn: { id: "running" } } });
      }
      return {};
    }
  }
  const api = {
    sameWorkspace: (a, b) => a.toLowerCase() === b.toLowerCase(),
    nativeStartupSettings: async () => ({ ...setup, preferences: { ...setup.preferences } }),
    nativeSettings: async (operation, args) => {
      if (operation === "agents" && args?.action === "save") { manageCalls.push({ operation, ...args }); return { ...setup, agents: setup.agents }; }
      if (operation === "select_model") setup.preferences.active_model = args.id;
      if (operation === "select_project") setup.preferences.workspace = args.workspace;
      return { ...setup, preferences: { ...setup.preferences } };
    },
  };
  const view = evaluate("../src/nativeView.ts", () => assert.fail("View must have no side-effect imports"));
  const context = evaluate("../src/nativeContext.ts", () => assert.fail("Context formatting must have no side-effect imports"));
  const terminalProtocol = evaluate("../src/terminalProtocol.ts", () => assert.fail("Terminal protocol must have no side-effect imports"));
  const chatStatus = evaluate("../src/chatStatus.ts", () => assert.fail("Status formatting must have no side-effect imports"));
  const transcriptWindow = evaluate("../src/transcriptWindow.ts", () => assert.fail("Windowing must have no side-effect imports"));
  const settingsPolicy = evaluate("../src/nativeSettingsPolicy.ts", () => assert.fail("Settings policy must have no side-effect imports"));
  const permissionModule = evaluate("../src/permissionMode.ts", () => assert.fail("Permission modes must have no side-effect imports"));
  const agentsModule = evaluate("../src/agents.ts", () => assert.fail("Agent helpers must have no side-effect imports"));
  const toolCardsModule = evaluate("../src/toolCards.ts", () => assert.fail("Tool summaries must have no side-effect imports"));
  const hostedStatusModule = evaluate("../src/hostedStatus.ts", () => assert.fail("Hosted status must have no side-effect imports"));
  const chatReleaseModule = evaluate("../src/chatRelease.ts", () => assert.fail("Chat release rules must have no side-effect imports"));
  const chatRunsModule = evaluate("../src/chatRuns.ts", () => assert.fail("Chat run tracking must have no imports"));
  function Markdown() {}
  function Voice() {}
  function Pictures() {}
  const picturesModule = evaluate("../src/pictures.ts", () => assert.fail("Picture helpers must have no side-effect imports"));
  picturesModule.preparePicture = async () => "data:image/png;base64,AA";     // the real one draws on a canvas
  const viewModeModule = evaluate("../src/viewMode.ts", () => assert.fail("View mode must have no side-effect imports"));
  const voiceFlowModule = evaluate("../src/voiceFlow.ts", () => assert.fail("Voice flow must have no side-effect imports"));
  const toolCard = evaluate("../src/ui/ToolCard.tsx", name => {
    if (name === "react") return hooks;
    if (name === "react/jsx-runtime") return { jsx, jsxs: jsx };
    if (name.endsWith("NativeCommand")) return { default: Command, __esModule: true };
    if (name.endsWith("toolCards")) return toolCardsModule;
    assert.fail(`Unexpected import ${name}`);
  });
  const learningModule = evaluate("../src/learning.ts", name => assert.fail(`Unexpected import ${name}`));
  const galleryModule = evaluate("../src/gallery.ts", name => assert.fail(`Unexpected import ${name}`));
  const plainErrorModule = evaluate("../src/plainError.ts", name => assert.fail(`Unexpected import ${name}`));
  const settingsModelModule = evaluate("../src/settingsModel.ts", name => assert.fail(`Unexpected import ${name}`));
  const transcriptItem = evaluate("../src/TranscriptItem.tsx", name => {
    if (name === "react") return hooks;
    if (name === "react/jsx-runtime") return { jsx, jsxs: jsx };
    if (name.endsWith("NativeMarkdown")) return { default: Markdown, __esModule: true };
    if (name.endsWith("NativeCommand")) return { default: Command, __esModule: true };
    if (name.endsWith("NativeVoice")) return { default: () => null, ReadAloud: Voice, __esModule: true };
    if (name.endsWith("ui/ToolCard")) return toolCard;
    if (name.endsWith("transcriptWindow")) return transcriptWindow;
    if (name.endsWith("ui/MessagePictures")) return { MessagePictures: Pictures };
    if (name.endsWith("ui/PlanProgress")) return { default: () => null, __esModule: true };
    if (name.endsWith("/learning")) return learningModule;
    assert.fail(`Unexpected import ${name}`);
  });
  const jobNoticesModule = evaluate("../src/jobNotices.ts", name => assert.fail(`Unexpected import ${name}`));
  const emptyChat = evaluate("../src/ui/EmptyChat.tsx", name => {
    if (name === "react/jsx-runtime") return { jsx, jsxs: jsx };
    if (name === "react") return hooks;
    if (name.endsWith("/gallery")) return galleryModule;
    if (name.endsWith(".css")) return {};
    assert.fail(`Unexpected import ${name}`);
  });
  const rosterComponent = evaluate("../src/ui/AgentRoster.tsx", name => {
    if (name === "react") return hooks;
    if (name === "react/jsx-runtime") return { jsx, jsxs: jsx };
    if (name.endsWith("agents")) return agentsModule;
    if (name.endsWith("NativeVoice")) return { playSpeech: async () => undefined };    // "Hear it" for a voice
    assert.fail(`Unexpected import ${name}`);
  });
  const teamModule = evaluate("../src/team.ts", () => assert.fail("Team helpers must have no side-effect imports"));
  const askCardModule = evaluate("../src/askCard.ts", () => assert.fail("Ask card wording must have no side-effect imports"));
  const swiggyModule = evaluate("../src/swiggy.ts", () => assert.fail("Swiggy wording must have no side-effect imports"));
  const askCard = evaluate("../src/NativeAskCard.tsx", name => {
    if (name === "react") return hooks;
    if (name === "react/jsx-runtime") return { jsx, jsxs: jsx };
    if (name.endsWith("askCard")) return askCardModule;
    if (name.endsWith("/swiggy")) return swiggyModule;
    if (name.endsWith("nativeView")) return view;
    if (name.endsWith("chatStatus")) return chatStatus;
    assert.fail(`Unexpected import ${name}`);
  });
  const goal = evaluate("../src/goalApi.ts", n => n === "@tauri-apps/api/core" ? { invoke: async () => ({}) } : assert.fail(n));
  function Settings() {}
  function Changes() {}
  function Terminal() {}
  function Command() {}
  function ContextPicker() {}
  function TaskChat() {}
  const App = evaluate("../src/NativeApp.tsx", name => {
    if (name === "react") return hooks;
    if (name.endsWith("/swiggy")) return swiggyModule;
    if (name === "react/jsx-runtime") return { jsx, jsxs: jsx };
    if (name === "@tauri-apps/api/core") return { invoke: async (command, args) => {
      if (command === "native_save_picture") { calls.push({ method: command, workspace: args.workspace, picture: args.picture }); return "Smara pictures/picture-1.png"; }
      if (command === "native_manage" && (args.request.action === "skills_match" || args.request.action === "skill_success")) { manageCalls.push(args.request); return args.request.action === "skills_match" ? { match: skillMatch } : { ok: true }; }
      if (command === "native_manage" && args.request.action === "mode") { modeCalls.push(args.request); if (failMode) throw new Error("Synthetic mode failure"); return { mode: args.request.mode }; }
      return { built: true, windowsTerminalBuild: terminalPlatformSupported };
    } };
    if (name.endsWith("TranscriptItem")) return transcriptItem;
    if (name === "./pictures") return picturesModule;
    if (name === "./viewMode") return viewModeModule;
    if (name === "./voiceFlow") return voiceFlowModule;
    if (name.endsWith("ui/AgentRoster")) return rosterComponent;
    if (name.endsWith("ui/EmptyChat")) return emptyChat;
    if (name.endsWith("jobNotices")) return jobNoticesModule;
    if (name.endsWith("ui/ToolCard")) return toolCard;
    if (name.endsWith("ui/NativeFiles")) return { default: () => null, __esModule: true };
    if (name.endsWith("ui/HostedPanel")) return { default: () => null, __esModule: true };
    if (name.endsWith("ui/WelcomeSignIn")) return { default: () => null, __esModule: true };
    if (name === "./permissionMode") return permissionModule;
    if (name.endsWith("ui/TeachPanel")) return { default: () => null, __esModule: true };
    if (name.endsWith("ui/HirePanel")) return { default: () => null, __esModule: true };
    if (name.endsWith("ui/UpdateBanner")) return { default: () => null, __esModule: true };
    if (name.endsWith("ui/BrowserPane")) return { default: () => null, __esModule: true };
    if (name === "./liveBrowser") return { pagesOpened: () => 0 };
    if (name.endsWith("ui/BrowserHandoff")) return { default: () => null, __esModule: true };
    if (name === "./handoff") return { handoffsAsked: () => 0, waitingBrowsers: () => [] };
    if (name === "./chatRelease") return chatReleaseModule;
    if (name === "./chatRuns") return chatRunsModule;
    if (name.endsWith("NativeBrowser")) return { default: () => null, __esModule: true };
    if (name.endsWith("/agents")) return agentsModule;
    if (name.endsWith("toolCards")) return toolCardsModule;
    if (name.endsWith("hostedStatus")) return hostedStatusModule;
    if (name.endsWith("transcriptWindow")) return transcriptWindow;
    if (name.endsWith("nativeSettingsPolicy")) return settingsPolicy;
    if (name.endsWith("NativeSettings")) return { default: Settings, __esModule: true };
    if (name.endsWith("NativeMemorySettings")) return { default: () => null, memoryShouldBeOn: () => false, __esModule: true };
    if (name === "./TaskChat") return { default: TaskChat, __esModule: true };
    if (name === "./taskChatView") return { chatTask: goals => goals.find(goal => !["completed", "stopped"].includes(goal.state)) ?? null, takesGuidance: goal => ["queued", "running", "awaiting_approval"].includes(goal.state) };
    if (name.endsWith("NativeTaskBoard")) return { default: () => null, __esModule: true };
    if (name.endsWith("NativeApprovals")) return { default: () => null, __esModule: true };
    if (name.endsWith("NativeAskCard")) return askCard;
    if (name === "./askCard") return askCardModule;
    if (name.endsWith("/team")) return teamModule;
    if (name.endsWith("ui/JobPanel")) return { default: () => null, __esModule: true };
    if (name.endsWith("ui/LearnedPanel")) return { default: () => null, __esModule: true };
    if (name.endsWith("ui/RoutinesPanel")) return { default: () => null, __esModule: true };
    if (name.endsWith("ui/AutomationsPanel")) return { default: () => null, __esModule: true };
    if (name === "./learning") return learningModule;
    if (name === "./plainError") return plainErrorModule;
    if (name === "./settingsModel") return settingsModelModule;
    if (name.endsWith("NativeVoice")) return { default: () => null, ReadAloud: () => null, __esModule: true };
    if (name.endsWith("NativeTalk")) return { default: () => null, __esModule: true };
    if (name.endsWith("goalApi")) return { ...goal, goalRequest: async (action, values = {}) => {
      goalCalls.push({ action, values: JSON.parse(JSON.stringify(values)) });
      if (action === "list") return { goals: goalRecord ? [goalRecord] : [], current_goal: goalRecord, service: { running: !!goalRecord } };
      return { id: values.id ?? goalRecord?.id };
    } };
    if (name.endsWith("NativeMarkdown")) return { default: () => null, __esModule: true };
    if (name.endsWith("NativeFilePreview")) return { default: () => null, __esModule: true };
    if (name.endsWith("NativeContextPicker")) return { default: ContextPicker, __esModule: true };
    if (name.endsWith("nativeContext")) return context;
    if (name.endsWith("NativeTerminal")) return { default: Terminal, __esModule: true };
    if (name.endsWith("NativeChanges")) return { default: Changes, __esModule: true, reviewRequest: async (workspace, operation, values) => { calls.push({ method: `review/${operation}`, workspace, values }); return operation === "capture" ? { snapshot: "synthetic-local-snapshot", excluded: 0 } : {}; } };
    if (name.endsWith("NativeCommand")) return { default: Command, __esModule: true };
    if (name.endsWith("NativeOutcome")) return { default: () => null, __esModule: true };
    if (name.endsWith("chatStatus")) return chatStatus;
    if (name.endsWith("nativeApi")) return api;
    if (name.endsWith("nativeRpc")) return { NativeRpc, RpcOutcomeUnknown };
    if (name.endsWith("nativeView")) return view;
    if (name.endsWith("terminalProtocol")) return terminalProtocol;
    if (name.endsWith("package.json")) return { version: "fixture" };
    if (name.endsWith(".css")) return {};
    assert.fail(`Unexpected import ${name}`);
  }).default;
  const nodes = () => {
    const result = [];
    const visit = node => { if (Array.isArray(node)) node.forEach(visit); else if (node && typeof node === "object") { result.push(node); visit(node.props?.children); } };
    visit(tree); return result;
  };
  const text = node => Array.isArray(node) ? node.map(text).join("") : node && typeof node === "object" ? text(node.props?.children) : String(node ?? "");
  const button = label => { const found = nodes().find(node => node.type === "button" && (text(node) === label || node.props["aria-label"] === label)); assert.ok(found, `Missing button ${label}`); return found; };
  const flush = async () => {
    for (let i = 0; i < 30; i++) {
      if (dirty) { dirty = false; cursor = 0; tree = App(); while (effects.length) effects.shift()(); }
      await Promise.resolve();
    }
    assert.equal(dirty, false, "State failed to settle");
  };
  const enter = async message => {
    nodes().find(node => node.type === "textarea" && node.props["aria-label"] === "Message Smara").props.onChange({ target: { value: message, style: {}, scrollHeight: 100 } });
    await flush();
  };
  const more = async () => { button("More").props.onClick(); await flush(); };
  const plus = async () => { button("Add to message").props.onClick(); await flush(); };
  return { releaseStart: () => releaseStart(), more, plus, calls, goalCalls, modeCalls, manageCalls, failModeSaves: value => { failMode = value; }, modePicker: () => nodes().find(node => node.type === "select" && node.props["aria-label"] === "Mode"), flush, button, nodes, text, enter, tick: async () => { for (const callback of [...timers]) callback(); await flush(); }, contextPicker: () => nodes().find(node => node.type === ContextPicker)?.props, emit: message => currentRpc.receive(message), terminal: () => nodes().find(node => node.type === Terminal)?.props, changes: () => nodes().find(node => node.type === Changes)?.props, failResume: () => { failResume = true; }, settings: () => nodes().find(node => node.type === Settings).props, model: () => nodes().find(node => node.type === "select" && node.props["aria-label"] === "Model") };
}

test("workers continue status polling after parent completion and have an explicit owning-runtime Stop", async () => {
  const f = fixture(); await f.flush(); await f.enter("Synthetic parallel task");
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} }); await f.flush();
  f.emit({ method: "item/started", params: { threadId: "new", item: { id: "spawn", type: "collabAgentToolCall", receiverThreadIds: ["worker"], agentsStates: {}, status: "inProgress" } } }); await f.flush();
  f.emit({ method: "turn/completed", params: { threadId: "new", turn: { id: "running", status: "completed" } } }); await f.flush();
  const before = f.calls.filter(call => call.method === "thread/turns/list").length;
  await f.tick();
  assert.ok(f.calls.filter(call => call.method === "thread/turns/list").length > before);
  assert.equal(f.button("New chat").props.disabled, false, "workers running in this chat do not stop the owner from opening another chat");
  f.button("Stop workers").props.onClick(); await f.flush();
  assert.ok(f.calls.some(call => call.method === "stop"));
  assert.equal(f.button("New chat").props.disabled, false);
  assert.equal(f.nodes().some(node => node.type === "button" && node.props.children === "Stop workers"), false);
});

test("foreign requests cannot grant authority in the selected conversation", async () => {
  const f = fixture(); await f.flush(); await f.enter("Synthetic task");
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} }); await f.flush();
  f.emit({ id: 8, method: "item/commandExecution/requestApproval", params: { threadId: "foreign", turnId: "other", command: "synthetic" } }); await f.flush();
  assert.equal(f.nodes().some(node => node.type === "button" && node.props.children === "Allow"), false);
  assert.equal(f.calls.some(call => call.method === "respond"), false);
});

test("malformed and duplicate-ID questions cannot crash chat or submit an answer", async () => {
  for (const questions of [null, {}, [{ id: "x", question: "one" }, { id: "x", question: "two" }]]) {
    const f = fixture(); await f.flush(); await f.enter("Synthetic task");
    f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} }); await f.flush();
    f.emit({ id: 9, method: "item/tool/requestUserInput", params: { threadId: "new", questions } }); await f.flush();
    assert.equal(f.nodes().some(node => node.type === "input" && node.props["aria-label"] !== "Search agents"), false, "no question field is shown (the agent search box is not one)");
    assert.equal(f.calls.some(call => call.method === "respond"), false);
    assert.equal(f.button("Stop response").props.disabled, false);
  }
});

test("turn snapshots are local, captured before acceptance and sealed after completion", async () => {
  const f = fixture(); await f.flush(); await f.enter("Synthetic coding task");
  f.button("Send message").props.onClick?.();
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
  await f.flush();
  assert.ok(f.calls.findIndex(call => call.method === "review/capture") < f.calls.findIndex(call => call.method === "turn/start"));
  f.emit({ method: "turn/completed", params: { threadId: "new", turn: { id: "running", status: "completed" } } });
  await f.flush();
  assert.equal(f.calls.filter(call => call.method === "review/seal").length, 1);
  assert.deepEqual(f.calls.find(call => call.method === "turn/start").params.input, [{ type: "text", text: "Synthetic coding task", text_elements: [] }]);
});

test("a pasted screenshot is saved in the project and sent as a picture, with or without words", async () => {
  const f = fixture(); await f.flush();
  const paste = (words, files) => {
    let kept = false;
    f.nodes().find(node => node.type === "textarea").props.onPaste({ clipboardData: { getData: () => words, files }, preventDefault() { kept = true; } });
    return kept;
  };
  assert.equal(paste("A1	B1", [{ type: "image/png", name: "image.png" }]), false, "copied cells paste as text");
  assert.equal(paste("", [{ type: "image/png", name: "image.png" }]), true);
  await f.flush();
  const waiting = () => f.nodes().filter(node => node.type === "img" && node.props.src === "data:image/png;base64,AA").length;
  assert.equal(waiting(), 1);
  assert.equal(f.button("Send message").props.disabled, false, "a picture alone can be sent");
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
  await f.flush(); await f.flush();
  assert.deepEqual(f.calls.find(call => call.method === "turn/start").params.input, [
    { type: "text", text: "Look at the attached picture.", text_elements: [] }, { type: "localImage", path: "C:/first/Smara pictures/picture-1.png" }]);
  const order = f.calls.map(call => call.method);
  assert.ok(order.indexOf("native_save_picture") < order.indexOf("review/capture"), "undoing a turn must not remove the owner's picture");
  assert.equal(waiting(), 0, "sent pictures leave the message box");
});

test("a message typed while a background task runs goes to that task, not to a new turn", async () => {
  const f = fixture({ backgroundGoal: true }); await f.flush(); await f.tick(); await f.enter("Also check the second sheet");
  assert.equal(f.button("Send message").props.disabled, false);
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
  await f.flush();
  assert.equal(f.calls.some(call => call.method === "turn/start"), false);
  assert.deepEqual(f.goalCalls.find(call => call.action === "feedback")?.values, { id: "fixturegoal", text: "Also check the second sheet" });
});

test("a background task is shown in the chat itself, with no separate goal panel", async () => {
  const f = fixture({ backgroundGoal: true }); await f.flush(); await f.tick();
  const chat = f.nodes().find(node => node.type?.name === "TaskChat");
  assert.equal(chat?.props.goalId, "fixturegoal");
  assert.equal(f.nodes().some(node => String(node.props?.className ?? "").includes("native-goal-status")), false);
});

test("coding goals get workspace-scoped write access while research goals stay read-only", async () => {
  for (const [prompt, expectedSandbox] of [["/goal fix the bug in this repository", "workspace-write"], ["/goal research the latest market size", "read-only"]]) {
    const f = fixture(); await f.flush(); await f.enter(prompt);
    f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
    await f.flush();
    assert.equal(f.goalCalls.find(call => call.action === "create")?.values.sandbox, expectedSandbox);
  }
});

test("Changes is readable during work but its writes stay locked; opening another chat is allowed", async () => {
  const f = fixture(); await f.flush(); await f.enter("Synthetic task");
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
  await f.flush(); await f.more(); f.button("Changes").props.onClick(); await f.flush();
  assert.equal(f.changes().locked, true);
  assert.equal(f.button("New chat").props.disabled, false);
  f.emit({ method: "turn/diff/updated", params: { threadId: "new", diff: "synthetic diff" } });
  await f.flush(); await f.more(); assert.ok(f.button("Changes"));
  assert.ok(f.nodes().some(node => node.props?.className === "signal-dot"), "the Changes button shows a dot while there are changes");
});

test("a user Git action synchronously blocks sending or changing project", async () => {
  const f = fixture(); await f.flush(); await f.more(); f.button("Changes").props.onClick(); await f.flush();
  f.changes().onBusyChange(true);
  await f.enter("Keep this draft");
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
  await f.flush();
  assert.equal(f.calls.some(call => call.method === "turn/start"), false);
  assert.equal(f.button("New chat").props.disabled, true);
  assert.equal(f.model().props.disabled, true);
  assert.equal(f.nodes().find(node => node.type === "textarea").props.value, "Keep this draft");
  f.changes().onBusyChange(false); await f.flush();
  assert.equal(f.button("Send message").props.disabled, false);
});

test("startup prepares a project without sending a turn; browsing any public site is on, coding workers are off", async () => {
  const f = fixture(); await f.flush();
  const connect = f.calls.find(call => call.method === "connect");
  assert.equal(connect.profile, "one");
  assert.equal(connect.readers, true); assert.equal(connect.workers, false); assert.deepEqual(connect.origins, ["*"]);
  assert.equal(f.calls.filter(call => call.method === "connect").length, 1);
  assert.equal(f.calls.some(call => call.method === "turn/start"), false);
  assert.equal(f.nodes().some(node => node.type === "button" && ["Connect", "Disconnect", "Manage settings"].includes(node.props.children)), false);
  assert.ok(f.model());
  await f.plus(); assert.ok(f.button("Add project files"));
});

test("saved project choices are restored without leaking to another project", async () => {
  const f = fixture({ projectOptions: { tools_enabled: true, workers_enabled: true, browser_origins: ["https://docs.python.org"] } });
  await f.flush();
  const first = f.calls.find(call => call.method === "connect");
  assert.equal(first.readers, true); assert.equal(first.workers, true);
  assert.deepEqual(first.origins, ["https://docs.python.org"]);
  await openProjects(f); await f.nodes().find(node => node.type === "button" && node.props.title === "C:/second").props.onClick(); await f.flush();
  assert.equal(f.calls.filter(call => call.method === "connect").at(-1).workers, false);
  await f.nodes().find(node => node.type === "button" && node.props.title === "C:/first").props.onClick(); await f.flush();
  assert.equal(f.calls.filter(call => call.method === "connect").at(-1).workers, true);
});

test("project files send references, not eager file contents, and clear only after acceptance", async () => {
  const f = fixture(); await f.flush();
  await f.plus(); f.button("Add project files").props.onClick(); await f.flush();
  f.contextPicker().onAttach([{ name: "report.pdf", path: "reports/report.pdf", directory: false, size: 42 }]);
  f.contextPicker().onClose(); await f.flush();
  await f.enter("Summarize this file");
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
  await f.flush();
  const input = f.calls.find(call => call.method === "turn/start").params.input;
  assert.equal(input.length, 1); assert.equal(input[0].type, "text");
  assert.match(input[0].text, /Summarize this file/);
  assert.match(input[0].text, /"reports\/report.pdf"/);
  assert.match(input[0].text, /ask before uploading/);
  assert.equal(f.nodes().some(node => node.props?.["aria-label"] === "Remove report.pdf"), false);
});

test("uncertain send preserves file context and project switches preserve separate drafts", async () => {
  const f = fixture({ unknownTurn: true }); await f.flush();
  await f.plus(); f.button("Add project files").props.onClick(); await f.flush();
  f.contextPicker().onAttach([{ name: "notes.txt", path: "notes.txt", directory: false, size: 4 }]);
  f.contextPicker().onClose(); await f.flush();
  await openProjects(f); await f.nodes().find(node => node.type === "button" && node.props.title === "C:/second").props.onClick(); await f.flush();
  assert.equal(f.nodes().some(node => node.props?.["aria-label"] === "Remove notes.txt"), false);
  await f.nodes().find(node => node.type === "button" && node.props.title === "C:/first").props.onClick(); await f.flush();
  assert.ok(f.button("Remove notes.txt"));
  await f.enter("Read notes");
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
  await f.flush();
  assert.ok(f.button("Remove notes.txt"));
  assert.equal(f.button("Remove notes.txt").props.disabled, true);
  assert.equal(f.calls.filter(call => call.method === "turn/start").length, 1);
});

test("the primary UI has no technical badge, tool dropdown or capabilities tab", () => {
  const app = readFileSync(new URL("../src/NativeApp.tsx", import.meta.url), "utf8");
  const settings = readFileSync(new URL("../src/NativeSettings.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(app, /sandbox-badge|toolsOpen|Manage settings|native-connection/);
  assert.doesNotMatch(settings, /tab === "capabilities"|"Capabilities"/);
  assert.match(settings, /action approvals remain required/);
});

test("setup help documents scope and gates provider checks behind confirmation", () => {
  const settings = readFileSync(new URL("../src/NativeSettings.tsx", import.meta.url), "utf8");
  assert.match(settings, /Help & setup/);
  assert.match(settings, /window\.confirm\(explanation\)/);
  assert.match(settings, /nativeProbe\(operation/);
  assert.match(settings, /fixed minimal requests/);
  assert.match(settings, /Full desktop\/computer control and unattended company operations are not enabled/);
});

test("closing Settings keeps the same chat connected, without a restart or a replay", async () => {
  const f = fixture(); await f.flush();
  await contact(f, "Kiran").props.onClick(); await f.flush();
  await f.button("Settings").props.onClick(); await f.flush();
  assert.equal(f.settings().locked, false);
  const stops = f.calls.filter(call => call.method === "stop").length;
  f.settings().onClose(); await f.flush();
  assert.equal(f.calls.filter(call => call.method === "stop").length, stops, "closing alone must not stop the runtime");
  assert.equal(f.calls.filter(call => call.method === "thread/resume").length, 1, "the chat was not reloaded");
  assert.equal(f.calls.some(call => call.method === "turn/start"), false);
});

test("each agent shows its latest conversation, and opening an agent resumes it", async () => {
  const agentRecord = (id, name) => ({ id, name, role: "Role " + name, icon: "", instructions: "", preset: true });
  const f = fixture({ agentRoster: { roster: [agentRecord("kiran", "Kiran"), agentRecord("rohan", "Rohan")], default: "kiran", assignments: { saved: "rohan" } } });
  await f.flush();
  assert.equal(f.text(contact(f, "Rohan")).includes("Saved chat"), true, "Rohan's row previews its conversation");
  assert.equal(f.text(contact(f, "Kiran")).includes("Saved chat"), false, "Kiran has no conversation yet");
  contact(f, "Rohan").props.onClick(); await f.flush();
  assert.equal(contact(f, "Rohan").props["aria-current"], "true");
  assert.ok(f.calls.some(call => call.method === "thread/resume" && call.params.threadId === "saved"), "opening Rohan resumes its latest conversation");
});

test("a new chat runs with the Smara rules first, then the selected agent's instructions", async () => {
  const agentRecord = (id, name, instructions) => ({ id, name, role: "Role " + name, icon: "🤖", instructions, preset: true });
  const f = fixture({ agentRoster: { roster: [agentRecord("kiran", "Kiran", ""), agentRecord("rohan", "Rohan", "Rohan rule: keep reminders polite.")], default: "kiran", assignments: {} } });
  await f.flush();
  const submit = async (text) => {
    await f.enter(text);
    f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
    await f.flush();
    f.emit({ method: "turn/completed", params: { threadId: "new", turn: { id: "running", status: "completed" } } }); await f.flush();
  };
  const starts = () => f.calls.filter(call => call.method === "thread/start");
  f.button("New chat").props.onClick(); await f.flush();
  await submit("First question");
  const plain = starts().at(-1).params.developerInstructions;
  f.nodes().find(node => node.type === "button" && node.props.className === "member-open" && f.text(node).includes("Rohan")).props.onClick(); await f.flush();
  f.button("New chat").props.onClick(); await f.flush();
  await submit("Second question");
  const withAgent = starts().at(-1).params.developerInstructions;
  assert.ok(withAgent.startsWith(plain), "the Smara rules come first, unchanged");
  assert.ok(withAgent.includes("Rohan rule: keep reminders polite."), "the selected agent's instructions are added");
  assert.ok(!plain.includes("Rohan rule"), "the default agent does not get another agent's instructions");
});

test("the owner can give an employee a man's or a woman's voice, and it is saved with them", async () => {
  const rohan = { id: "rohan", name: "Rohan", role: "Dues", icon: "", instructions: "", preset: true, voice: "rahul", voice_gender: "male" };
  const f = fixture({ agentRoster: { roster: [{ id: "kiran", name: "Kiran", role: "Accounts", icon: "", instructions: "", preset: true }, rohan],
    default: "kiran", assignments: {}, voices: { female: ["ishita", "priya"], male: ["rahul", "shubh"] } } });
  await f.flush();
  f.button("Edit Rohan").props.onClick(); await f.flush();
  const form = () => f.nodes().find(node => node.type?.name === "AgentForm").props;
  assert.equal(form().draft.voice, "rahul", "the form shows Rohan's own voice");
  assert.deepEqual(form().voices, { female: ["ishita", "priya"], male: ["rahul", "shubh"] }, "both kinds of voice are offered");
  form().onChange({ voice: "shubh" }); await f.flush();
  form().onSubmit(); await f.flush();
  const saved = f.manageCalls.find(call => call.operation === "agents" && call.action === "save");
  assert.equal(saved?.agent.voice, "shubh");
  assert.equal(saved?.agent.id, "rohan");
});

test("an empty chat names the agent and a starter prompt fills the composer without sending", async () => {
  const agentRecord = (id, name) => ({ id, name, role: "Role " + name, icon: "📒", instructions: "", preset: true });
  const f = fixture({ agentRoster: { roster: [agentRecord("kiran", "Kiran")], default: "kiran", assignments: {} } }); await f.flush();
  const empty = () => f.nodes().find(node => typeof node.props?.onPick === "function" && node.props?.agent);
  assert.ok(empty(), "the empty state is shown before a chat is open");
  assert.equal(empty().props.agent.name, "Kiran");
  empty().props.onPick("Who owes me the most this month?"); await f.flush();
  assert.equal(f.nodes().find(node => node.type === "textarea").props.value, "Who owes me the most this month?");
  assert.equal(f.calls.some(call => call.method === "turn/start"), false, "a starter fills the composer; it does not send");
});

test("earlier conversations load above the open one, under a dated divider", async () => {
  const f = fixture({ olderChats: [{ id: "older", preview: "Older question", updatedAt: 1_000_000_000 }] });
  await f.flush();
  contact(f, "Kiran").props.onClick(); await f.flush();
  f.button("Show earlier conversations (1)").props.onClick(); await f.flush();
  const divider = f.nodes().find(node => node.props?.item?.kind === "separator");
  assert.ok(divider, "a divider marks the start of the earlier conversation");
  assert.match(divider.props.item.text, /Older question|older/);
  assert.equal(f.nodes().some(node => node.type === "button" && f.text(node).startsWith("Show earlier conversations")), false, "loaded once");
});

test("opening Settings keeps the chat connected; only a save that needs a restart stops the runtime", async () => {
  const f = fixture(); await f.flush();
  await contact(f, "Kiran").props.onClick(); await f.flush();
  const stops = () => f.calls.filter(call => call.method === "stop").length;
  const before = stops();
  await f.button("Settings").props.onClick(); await f.flush();
  assert.equal(stops(), before, "opening Settings must not stop the runtime");
  await f.settings().call("save_memory", { secret: "", memory: { enabled: true, scope: "personal", user_id: "u" } }); await f.flush();
  assert.equal(stops(), before, "a memory save must not stop the runtime");
  await f.settings().call("save_model", { profile: { id: "one", label: "Offline one", model: "offline-one" } }); await f.flush();
  assert.equal(stops(), before + 1, "saving the running model stops the runtime first");
});

test("closing Settings restarts the runtime only when tool, worker or site options changed", async () => {
  const f = fixture(); await f.flush();
  await contact(f, "Kiran").props.onClick(); await f.flush();
  const count = method => f.calls.filter(call => call.method === method).length;
  await f.button("Settings").props.onClick(); await f.flush();
  const stops = count("stop"), connects = count("connect");
  f.settings().onClose(); await f.flush();
  assert.equal(count("stop"), stops, "unchanged options must not restart the runtime");
  assert.equal(count("connect"), connects);
  await f.button("Settings").props.onClick(); await f.flush();
  f.settings().onToolsChange(false); await f.flush();
  f.settings().onClose(); await f.flush();
  // connect() also issues a stop of its own (a no-op on a client that already stopped), so assert "at least one more".
  assert.ok(count("stop") > stops, "a changed tool option stops the runtime");
  assert.equal(count("connect"), connects + 1, "and starts it again with the new option");
  assert.equal(f.calls.filter(call => call.method === "connect").at(-1).readers, false);
  // Parallel workers are part of the same start options.
  const connectsBeforeWorkers = count("connect");
  await f.button("Settings").props.onClick(); await f.flush();
  f.settings().onWorkersChange(true); await f.flush();
  f.settings().onClose(); await f.flush();
  assert.equal(count("connect"), connectsBeforeWorkers + 1, "a changed worker option restarts the runtime");
  assert.equal(f.calls.filter(call => call.method === "connect").at(-1).workers, true);
  // Browser sites are part of the same start options: changing them restarts too.
  await f.button("Settings").props.onClick(); await f.flush();
  f.settings().onOriginsChange("https://example.com"); await f.flush();
  f.settings().onClose(); await f.flush();
  assert.ok(count("stop") > stops + 1, "a changed site list stops the runtime");
  assert.deepEqual(f.calls.filter(call => call.method === "connect").at(-1).origins, ["https://example.com"]);
});

test("composer model selection restarts the idle context and preserves history and draft", async () => {
  const f = fixture(); await f.flush();
  await contact(f, "Kiran").props.onClick(); await f.flush();
  await f.enter("My unsubmitted draft");
  await f.model().props.onChange({ target: { value: "two" } }); await f.flush();
  assert.equal(f.calls.filter(call => call.method === "connect").at(-1).profile, "two");
  assert.equal(f.calls.filter(call => call.method === "thread/resume").length, 2);
  assert.equal(f.calls.filter(call => call.method === "thread/resume").at(-1).params.model, "offline-two");
  assert.equal(f.calls.filter(call => call.method === "thread/resume").at(-1).params.modelProvider, "smara_chat_adapter");
  assert.equal(f.nodes().find(node => node.type === "textarea").props.value, "My unsubmitted draft");
  assert.equal(f.calls.some(call => call.method === "turn/start"), false);
});

test("leaving settings waits for configuration writes instead of starting stale setup", async () => {
  const f = fixture(); await f.flush();
  await f.button("Settings").props.onClick(); await f.flush();
  f.settings().onPendingChange(true); await f.flush();
  assert.equal(f.button("New chat").props.disabled, true);
  f.settings().onClose(); f.button("New chat").props.onClick(); await f.flush();
  assert.ok(f.settings());
  assert.equal(f.calls.filter(call => call.method === "connect").length, 1);
  f.settings().onPendingChange(false); await f.flush();
  f.settings().onClose(); await f.flush();
  // The chat is already connected with the settings it was saved under, so closing does not start it again.
  assert.equal(f.calls.filter(call => call.method === "connect").length, 1);
});

test("project changes never restore a different project's thread or carry optional permissions", async () => {
  const f = fixture(); await f.flush();
  await contact(f, "Kiran").props.onClick(); await f.flush();
  await f.button("Settings").props.onClick(); await f.flush();
  f.settings().onToolsChange(true); f.settings().onWorkersChange(true); f.settings().onOriginsChange("https://example.com"); await f.flush();
  await openProjects(f);
  const project = f.nodes().find(node => node.type === "button" && node.props.title === "C:/second");
  await project.props.onClick(); await f.flush();
  const last = f.calls.filter(call => call.method === "connect").at(-1);
  assert.equal(last.workspace, "C:/second"); assert.equal(last.readers, true); assert.equal(last.workers, false); assert.deepEqual(last.origins, ["*"]);   // defaults, never the other project's choices
  assert.equal(f.calls.filter(call => call.method === "thread/resume").length, 1);
});

test("startup failure settles without an automatic retry loop; recovery is explicit", async () => {
  const f = fixture({ startupFailure: true }); await f.flush(); await f.flush();
  assert.equal(f.calls.filter(call => call.method === "connect").length, 1);
  await f.button("Retry setup").props.onClick(); await f.flush();
  assert.equal(f.calls.filter(call => call.method === "connect").length, 2);
  assert.equal(f.calls.some(call => call.method === "turn/start"), false);
});

test("an unknown turn remains locked and cannot be automatically resent", async () => {
  const f = fixture({ unknownTurn: true }); await f.flush(); await f.enter("Do not repeat this");
  const submit = f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit;
  submit({ preventDefault() {} }); submit({ preventDefault() {} }); await f.flush();
  assert.equal(f.calls.filter(call => call.method === "turn/start").length, 1);
  assert.ok(f.button("Recover chat"));
  assert.equal(f.model().props.disabled, true);
  assert.equal(f.nodes().find(node => node.type === "textarea").props.value, "Do not repeat this");
});

test("failed history restoration cannot silently send a reply into a new chat", async () => {
  const f = fixture(); await f.flush();
  await contact(f, "Kiran").props.onClick(); await f.flush();
  await f.button("Settings").props.onClick(); await f.flush();
  // Closing restarts only when an option changed, so change one: the restart reloads the saved chat, and that reload fails.
  f.failResume(); f.settings().onToolsChange(false); await f.flush(); f.settings().onClose(); await f.flush(); await f.enter("Reply to saved history");
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} }); await f.flush();
  assert.equal(f.calls.some(call => call.method === "thread/start" || call.method === "turn/start"), false);
});

test("interactive terminal starts only on supported Windows builds and uses only the native sandbox", async () => {
  const f = fixture({ terminalPlatformSupported: true }); await f.flush();
  await f.more(); f.button("Terminal").props.onClick(); await f.flush();
  await f.terminal().onStart(); await f.flush();
  assert.equal(f.terminal().interactiveSupported, true);
  assert.equal(f.calls.some(call => call.method === "windowsSandbox/readiness"), true);
  const command = f.calls.find(call => call.method === "command/exec");
  assert.ok(command);
  assert.equal(command.params.tty, true);
  assert.equal(command.params.sandboxPolicy.networkAccess, false);
  assert.equal(command.params.sandboxPolicy.writableRoots.length, 1);
  const unsupported = fixture({ terminalPlatformSupported: false }); await unsupported.flush();
  await unsupported.more(); unsupported.button("Terminal").props.onClick(); await unsupported.flush();
  await unsupported.terminal().onStart(); await unsupported.flush();
  assert.equal(unsupported.terminal().interactiveSupported, false);
  assert.equal(unsupported.calls.some(call => call.method === "command/exec"), false);
  const terminal = readFileSync(new URL("../src/NativeTerminal.tsx", import.meta.url), "utf8");
  assert.match(terminal, /without the verified MXC backend/);
  assert.match(terminal, /No interactive shell will start/);
  const backend = readFileSync(new URL("../src-tauri/src/native_runtime.rs", import.meta.url), "utf8");
  assert.match(backend, /const WINDOWS_SANDBOX_STREAMING_SUPPORTED: bool = cfg!\(target_os = "windows"\)/);
  assert.match(backend, /if !activity\.windows_sandbox_ready/);
});

const released = f => f.calls.filter(call => call.method === "thread/unsubscribe").map(call => call.params.threadId);
const submitMessage = async (f, message) => {
  await f.enter(message);
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
  await f.flush();
};

test("leaving a chat lets the engine close that chat's helper programs", async () => {
  const f = fixture(); await f.flush();
  await contact(f, "Kiran").props.onClick(); await f.flush();
  assert.deepEqual(released(f), [], "the open chat is kept");
  f.button("New chat").props.onClick(); await f.flush();
  assert.deepEqual(released(f), ["saved"]);
  await submitMessage(f, "A second chat");
  f.emit({ method: "turn/completed", params: { threadId: "new", turn: { id: "running", status: "completed" } } }); await f.flush();
  contact(f, "Kiran").props.onClick(); await f.flush();
  assert.deepEqual(released(f), ["saved", "new"], "going back releases the chat just left, never the one being opened");
  assert.equal(f.calls.filter(call => call.method === "thread/resume").at(-1).params.threadId, "saved", "a released chat is opened again as before");
});

test("a chat with a command still running is kept loaded", async () => {
  const f = fixture(); await f.flush();
  await submitMessage(f, "Start the local server");
  f.emit({ method: "item/started", params: { threadId: "new", item: { id: "run", type: "commandExecution", command: "serve", status: "inProgress" } } }); await f.flush();
  f.emit({ method: "turn/completed", params: { threadId: "new", turn: { id: "running", status: "completed" } } }); await f.flush();
  f.button("New chat").props.onClick(); await f.flush();
  assert.deepEqual(released(f), []);
});

test("the chosen mode is saved on this PC for the browser helper: at start, and before the picker shows a new choice", async () => {
  const f = fixture();
  await f.flush();
  assert.deepEqual(f.modeCalls, [], "saving the mode waits until the first screen is up (it starts a whole Python program)");
  await f.tick();
  const sent = () => JSON.parse(JSON.stringify(f.modeCalls));          // built inside the app's own context
  assert.deepEqual(sent(), [{ operation: "browser_control", action: "mode", mode: "normal" }], "the mode the window starts with is sent once");
  assert.equal(f.modePicker().props.value, "normal");
  await f.modePicker().props.onChange({ target: { value: "plan" } }); await f.flush();
  assert.deepEqual(sent().at(-1), { operation: "browser_control", action: "mode", mode: "plan" });
  assert.equal(f.modePicker().props.value, "plan");
  f.failModeSaves(true);
  await f.modePicker().props.onChange({ target: { value: "ask" } }); await f.flush();
  assert.equal(f.modePicker().props.value, "plan", "when the helper could not be told, the mode stays as it was");
  assert.match(f.text(f.nodes().find(node => node.props?.role === "alert")), /The mode was not changed/);
});

const buttonsNamed = (f, label) => f.nodes().filter(node => node.type === "button" && (f.text(node) === label || node.props["aria-label"] === label));

test("the calm default view: one top bar with a status dot and More, and the tools wait inside More", async () => {
  const f = fixture(); await f.flush();
  for (const label of ["Approvals", "Task board", "Changes", "Terminal", "Job & rules", "How Smara works", "Teach"]) assert.equal(buttonsNamed(f, label).length, 0, `${label} is not in the top bar`);
  const dot = f.nodes().find(node => node.type === "button" && node.props.className === "hosted-status");
  assert.ok(dot, "one status dot");
  assert.match(dot.props["aria-label"], /^Hosted: /, "the dot keeps its words for hover and screen readers");
  assert.equal(f.text(dot), "", "no connection sentence in the bar itself");
  await f.more();
  for (const label of ["Approvals", "Task board", "Changes", "Terminal", "Browser", "Files", "Teach an employee"]) assert.ok(f.button(label), `${label} is reachable from More`);
  assert.ok(buttonsNamed(f, "How Smara works").length + buttonsNamed(f, "Job & rules").length === 1, "the job and rules sheet is reachable");
});

test("More lists conversation actions only for an open conversation, and choosing an item closes it", async () => {
  const f = fixture(); await f.flush(); await f.more();
  const labels = f.nodes().filter(node => node.props?.role === "menuitem").map(node => f.text(node));
  assert.ok(labels.includes("Approvals")); assert.ok(!labels.includes("Rename conversation") || labels.includes("Archive conversation"));
  f.button("Task board").props.onClick(); await f.flush();
  assert.equal(f.nodes().some(node => node.props?.role === "menu"), false, "the menu closes");
});

test("the team list shows a name and one line, not roles or times", async () => {
  const f = fixture(); await f.flush();
  const rows = f.nodes().filter(node => node.type === "button" && node.props.className === "member-open");
  assert.ok(rows.length >= 2);
  for (const row of rows) {
    const classes = []; const walk = n => { if (Array.isArray(n)) n.forEach(walk); else if (n && typeof n === "object") { classes.push(n.props?.className); walk(n.props?.children); } }; walk(row);
    assert.ok(classes.includes("member-name")); assert.ok(classes.includes("member-status"));
    assert.ok(!classes.includes("member-role") && !classes.includes("contact-time"), "no role label or timestamp in the list");
  }
  assert.equal(f.nodes().filter(node => node.type === "input" && node.props.type === "search").length, 0, "no search box for a small team");
});

test("the composer is one box: plus for files and pictures, quiet mode and model chips, one mic or Send", async () => {
  const f = fixture(); await f.flush();
  assert.equal(buttonsNamed(f, "Add project files").length, 0); assert.equal(buttonsNamed(f, "Add pictures").length, 0);
  await f.plus();
  assert.ok(f.button("Add project files")); assert.ok(f.button("Add pictures"));
  const mode = f.modePicker();
  assert.deepEqual(Array.from(mode.props.children, option => option.props.children), ["Ask every step", "Auto", "Full auto", "Look only"], "the four modes keep their ids and have plain names");
  assert.match(mode.props.className, /chip/);
  assert.equal(buttonsNamed(f, "Send message").length, 0, "nothing to send yet");
  const voice = f.nodes().find(node => node.props?.hidden === false && typeof node.props?.onTranscript === "function");
  assert.ok(voice, "the mic is shown while the box is empty");
  await f.enter("Total the dues");
  assert.equal(buttonsNamed(f, "Send message").length, 1, "typing swaps the mic for Send");
  assert.equal(f.nodes().find(node => typeof node.props?.onTranscript === "function").props.hidden, true);
});

test("the simple view keeps approvals, secret paths and mode rules where they were", () => {
  const app = readFileSync(new URL("../src/NativeApp.tsx", import.meta.url), "utf8");
  assert.match(app, /<NativeAskCard /, "the approval card still replaces the composer while a request waits");
  assert.match(app, /approvals\.length > 0/);
  // 31 Dec 2026: the mode can be changed while a reply runs (screen and browser steps read it before every step); only a save in
  // progress locks it, and Look only offers Switch to Auto above the message box.
  assert.match(app, /className="mode-picker chip".{0,200}? disabled=\{modePending\} onChange/, "the mode picker is only locked while the mode is being saved");
  assert.match(app, /await changeMode\("normal"\);[\s\S]{0,300}"Switch to Auto and do it" : "Switch to Auto"/);
  // When Look only stopped a step and the reply is over, the bar stays and its button goes ahead in the owner's visible words.
  assert.match(app, /lookOnlyNote\(mode, busy \|\| stoppedHere,/);
  assert.match(app, /send\("Auto is on now\. Go ahead with what Look only stopped\."\)/);
  assert.match(app, /textInput\(APP_NOTE \+ LOOK_ONLY_REASON\)/);
  assert.match(app, /onChange=\{event => void changeMode\(/);
});

const BLOCK = '<smara-skill name="Monthly GST summary" version="2">\nFollow these steps.\n1. Read the file\n</smara-skill>';
const sendNow = async f => { f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} }); await f.flush(); };

test("a saved skill that fits is chosen by code, handed to the model with the message, and counted when the job finishes fine", async () => {
  const f = fixture({ skillMatch: { name: "Monthly GST summary", block: BLOCK } }); await f.flush();
  await f.enter("Make the monthly GST summary for November"); await sendNow(f);
  const asked = f.manageCalls.find(call => call.action === "skills_match");
  assert.equal(asked.agent_id, "kiran"); assert.equal(asked.text, "Make the monthly GST summary for November");
  const sent = f.calls.find(call => call.method === "turn/start").params.input[0].text;
  assert.ok(sent.startsWith("Make the monthly GST summary for November") && sent.includes(BLOCK), "the words first, then the skill block");
  assert.equal(f.manageCalls.some(call => call.action === "skill_success"), false, "not counted until the job has finished");
  f.emit({ method: "turn/completed", params: { threadId: "new", turn: { id: "running", status: "completed" } } }); await f.flush();
  const counted = f.manageCalls.filter(call => call.action === "skill_success");
  assert.equal(counted.length, 1); assert.equal(counted[0].agent_id, "kiran"); assert.equal(counted[0].name, "Monthly GST summary");
});

test("a message with no matching skill goes out unchanged and counts nothing", async () => {
  const f = fixture(); await f.flush();
  await f.enter("Tell me a joke"); await sendNow(f);
  assert.equal(f.calls.find(call => call.method === "turn/start").params.input[0].text, "Tell me a joke");
  f.emit({ method: "turn/completed", params: { threadId: "new", turn: { id: "running", status: "completed" } } }); await f.flush();
  assert.equal(f.manageCalls.some(call => call.action === "skill_success"), false);
});

test("after a job of many steps Smara offers to save how it was done, and one tap sends the save request", async () => {
  const f = fixture(); await f.flush();
  await f.enter("Make the October report"); await sendNow(f);
  for (let n = 1; n <= 4; n++) f.emit({ method: "item/completed", params: { threadId: "new", item: { id: "c" + n, type: "commandExecution", command: "step " + n, status: "completed", exitCode: 0, aggregatedOutput: "" } } });
  f.emit({ method: "item/completed", params: { threadId: "new", item: { id: "done", type: "agentMessage", text: "The report is ready." } } });
  f.emit({ method: "turn/completed", params: { threadId: "new", turn: { id: "running", status: "completed" } } }); await f.flush();
  const offer = f.nodes().find(node => node.props?.className === "skill-offer");
  assert.ok(offer, "the offer shows under the finished answer");
  const save = f.button("Save how I did this"); await save.props.onClick(); await f.flush();
  const starts = f.calls.filter(call => call.method === "turn/start");
  assert.match(starts.at(-1).params.input[0].text, /^Save how you did this as a skill/);
  assert.equal(f.manageCalls.filter(call => call.action === "skills_match").length, 1, "the save request itself is not matched against skills");
});

test("a quick answer does not offer a skill, and Not now hides the offer", async () => {
  const quick = fixture(); await quick.flush();
  await quick.enter("What is GST?"); await sendNow(quick);
  quick.emit({ method: "item/completed", params: { threadId: "new", item: { id: "a1", type: "agentMessage", text: "A tax." } } });
  quick.emit({ method: "turn/completed", params: { threadId: "new", turn: { id: "running", status: "completed" } } }); await quick.flush();
  assert.equal(quick.nodes().some(node => node.props?.className === "skill-offer"), false);
  const f = fixture(); await f.flush();
  await f.enter("Make the October report"); await sendNow(f);
  for (let n = 1; n <= 4; n++) f.emit({ method: "item/completed", params: { threadId: "new", item: { id: "c" + n, type: "commandExecution", command: "step " + n, status: "completed", exitCode: 0, aggregatedOutput: "" } } });
  f.emit({ method: "item/completed", params: { threadId: "new", item: { id: "done", type: "agentMessage", text: "Ready." } } });
  f.emit({ method: "turn/completed", params: { threadId: "new", turn: { id: "running", status: "completed" } } }); await f.flush();
  await f.button("Not now").props.onClick(); await f.flush();
  assert.equal(f.nodes().some(node => node.props?.className === "skill-offer"), false);
});

test("a message sent while the engine is still starting waits for it and goes out once it is ready", async () => {
  const f = fixture({ slowStart: true });
  await f.flush(); await f.enter("Synthetic first message");
  assert.equal(f.button("Send message").props.disabled, false, "Send works while the engine starts");
  const submit = () => f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
  submit(); await f.flush();
  assert.equal(f.calls.some(call => call.method === "turn/start"), false, "nothing is sent before the engine is up");
  assert.equal(f.button("Send message").props.disabled, true, "a second press cannot queue the same message twice");
  assert.match(f.text(f.nodes().find(node => node.props?.role === "status")), /Sending as soon as Smara is ready/);
  f.releaseStart(); await f.flush();
  assert.equal(f.calls.filter(call => call.method === "connect").length, 1, "the waiting message used the one start, not a second one");
  assert.equal(f.calls.filter(call => call.method === "turn/start").length, 1);
});

test("the list of earlier chats loads in the background: a slow list never holds the first message back", async () => {
  const f = fixture({ hangList: true });
  await f.flush(); await f.enter("Synthetic first message");
  assert.equal(f.button("Send message").props.disabled, false);
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} }); await f.flush();
  assert.equal(f.calls.filter(call => call.method === "turn/start").length, 1, "the message went out while the list was still loading");
});

const sendTyped = async (f, words) => {
  await f.enter(words);
  f.nodes().find(node => node.type === "form" && node.props.className === "native-composer").props.onSubmit({ preventDefault() {} });
  await f.flush();
};

test("a second chat can be started and run while the first is still working", async () => {
  const f = fixture(); await f.flush();
  await contact(f, "Kiran").props.onClick(); await f.flush();
  await sendTyped(f, "First job");
  assert.equal(f.calls.filter(call => call.method === "turn/start").length, 1);
  assert.equal(f.button("New chat").props.disabled, false, "New chat stays available while a chat works");
  f.button("New chat").props.onClick(); await f.flush();
  assert.equal(f.nodes().find(node => node.type === "textarea" && node.props["aria-label"] === "Message Smara").props.value, "", "the new chat starts with an empty box");
  await sendTyped(f, "Second job");
  const starts = f.calls.filter(call => call.method === "turn/start");
  assert.equal(starts.length, 2, "both jobs were handed to the engine");
  assert.notEqual(starts[0].params.threadId, starts[1].params.threadId, "each in its own chat");
});

test("a chat that finishes in the background is flagged in the sidebar, and opening it clears the flag", async () => {
  const f = fixture(); await f.flush();
  await contact(f, "Kiran").props.onClick(); await f.flush();
  await sendTyped(f, "First job");
  assert.match(f.text(contact(f, "Kiran")), /Working|Replying/);
  f.button("New chat").props.onClick(); await f.flush();
  f.emit({ method: "turn/completed", params: { threadId: "saved", turn: { id: "running", status: "completed" } } }); await f.flush();
  assert.match(f.text(contact(f, "Kiran")), /Finished/, "the finished chat says so in plain words");
  await contact(f, "Kiran").props.onClick(); await f.flush();
  assert.doesNotMatch(f.text(contact(f, "Kiran")), /Finished/);
});

test("a request from another chat shows as a line, not in place of this chat's message box", async () => {
  const f = fixture(); await f.flush();
  await contact(f, "Kiran").props.onClick(); await f.flush();
  await sendTyped(f, "First job");
  f.button("New chat").props.onClick(); await f.flush();
  f.emit({ id: 41, method: "item/commandExecution/requestApproval", params: { threadId: "saved", turnId: "running", command: "synthetic" } }); await f.flush();
  assert.equal(f.nodes().some(node => node.type === "button" && node.props.children === "Allow"), false, "no Allow button for a request that belongs to another chat");
  assert.ok(f.nodes().some(node => node.type === "textarea" && node.props["aria-label"] === "Message Smara"), "the message box stays");
  const line = f.nodes().find(node => node.type === "button" && node.props.className === "elsewhere-ask");
  assert.ok(line, "a line says another chat needs the owner");
  assert.match(f.text(line), /needs your OK in another chat/);
  assert.match(f.text(contact(f, "Kiran")), /Needs your OK/);
  line.props.onClick(); await f.flush();
  assert.equal(f.nodes().some(node => node.props?.className === "elsewhere-ask"), false, "opening that chat removes the line");
});

test("a change that restarts Smara waits while another chat is working, instead of cutting it off", async () => {
  const f = fixture(); await f.flush();
  await contact(f, "Kiran").props.onClick(); await f.flush();
  await sendTyped(f, "First job");
  f.button("New chat").props.onClick(); await f.flush();
  const stopsBefore = f.calls.filter(call => call.method === "stop").length;
  await f.model().props.onChange({ target: { value: "two" } }); await f.flush();
  assert.equal(f.calls.filter(call => call.method === "stop").length, stopsBefore, "the engine was not restarted");
  assert.match(f.text(f.nodes().find(node => node.props?.role === "alert") ?? { props: { children: "" } }) || "", /still working|restarts Smara/i);
});

test("Talk sits in the chat, and the chat keeps showing the newest message", () => {
  const app = readFileSync(new URL("../src/NativeApp.tsx", import.meta.url), "utf8");
  const talk = readFileSync(new URL("../src/NativeTalk.tsx", import.meta.url), "utf8");
  // The bar takes the message box's place in the footer; the whole conversation stays on screen above it.
  const footer = app.slice(app.indexOf("<footer>"), app.indexOf("</footer>"));
  assert.match(footer, /\{talkOpen && <NativeTalk /, "Talk is rendered in the footer");
  assert.match(footer, /mineApprovals\[0\] \? askCard : talkOpen \? null/, "an approval card still shows while talking");
  assert.equal(app.slice(0, app.indexOf("<footer>")).includes("<NativeTalk"), false, "no full-window Talk over the chat");
  assert.doesNotMatch(talk, /aria-modal|talk-captions/, "Talk no longer covers the chat with its own last-turn captions");
  // Long answers do not leave the chat behind; scrolling up to read stops following; sending brings the newest back.
  assert.match(app, /followRef\.current = pane\.scrollHeight - pane\.scrollTop - pane\.clientHeight < 80/);
  assert.match(app, /if \(\(force \|\| followRef\.current\) && scrollFrameRef\.current === null\)/);
  assert.match(app, /busyRef\.current = true; stickRef\.current = true;/);
  assert.match(app, /"turn\/steer"[^\n]*\n\s*stickRef\.current = true;/);
});

test("a card never puts the keyboard on Allow, and Talk does not drop words said as a card comes up", () => {
  const card = readFileSync(new URL("../src/NativeAskCard.tsx", import.meta.url), "utf8");
  const talk = readFileSync(new URL("../src/NativeTalk.tsx", import.meta.url), "utf8");
  assert.equal(/autoFocus/.test(card), false, "Enter or Space meant for something else must not approve a card");
  assert.match(card, /<section ref=\{card\} tabIndex=\{-1\}/, "the card itself takes the focus");
  assert.match(card, /card\.current\?\.focus\(\{ preventScroll: true \}\); \}, \[request\.id\]\)/);
  assert.match(talk, /if \(approvalRef\.current\) \{ setNote\("Answer the card first, then say that again\."\); move\("approval"\); return; \}/);
});

test("only the owner's own words are read for 'don't ask', before the message reaches Smara", () => {
  // The message box and Talk are the owner's words; a teammate's report and a button's own text never are (31 Dec 2026).
  const app = readFileSync(new URL("../src/NativeApp.tsx", import.meta.url), "utf8");
  assert.match(app, /const ownWords = overrideText === undefined \|\| spoken;/);
  assert.match(app, /onSend=\{text => void send\(text, true\)\}/);
  assert.match(app, /void send\(reportBackText\(next\)\)/);                       // a report: not the owner's words
  assert.match(app, /if \(ownWords\) await noteOwnerWords\(id, words\);\s+await clientRef\.current!\.request\("turn\/start"/);
  assert.match(app, /if \(ownWords\) await noteOwnerWords\(id, words\);\s+await clientRef\.current!\.request\("turn\/steer"/);
  assert.match(app, /await noteOwnerWords\(`job:\$\{shownTask!\.id\}`, textToSend\);/);
  assert.match(app, />Ask me again</);
  assert.match(app, /if \(!MENTIONS_ASKING\.test\(text\)\) return;/);              // an ordinary message is not held back
});
