// Preview only: sample data in place of the Tauri backend, so the real UI can be seen and screenshotted in a browser.
import { emit } from "./mock-event";
import hireCatalog from "./hire-catalog.json";

const WORKSPACE = "C:/Users/owner/Shop";
const nowSeconds = () => Date.now() / 1000;
let listCalls = 0;
let sentCount = 0;
const savedPictures = new Map<string, string>();
const computerOn = new URLSearchParams(window.location.search).get("access") === "on";
/** ?live=1: a message starts a turn that streams an answer and ends, like the engine; ?turnMs=8000 sets how long it takes. */
const live = new URLSearchParams(window.location.search).get("live") === "1";
const turnMs = Number(new URLSearchParams(window.location.search).get("turnMs") ?? 4000);

const setup = {
  preferences: {
    projects: [{ workspace: WORKSPACE, label: "Demo Shop" }],
    workspace: WORKSPACE, active_model: "glm", search_provider: "tavily",
  },
  profiles: [{ id: "glm", label: "glm5.3", provider: "custom", base_url: "https://example.test/v1", model: "glm5.3",
    auth_header: "authorization", credential_name: "GLM_KEY", updated_at: "" }],
  credentials: [],
  search: { provider: "tavily", configured: true, network_tested: false, detail: "" },
  memory: { enabled: false, user_id: "", scope: "project", configured: false, sdk_available: false, endpoint: "",
    network_tested: false, detail: "", writes: {}, last_activity: null,
    account: { signed_in: true, on: true, shop: "Sharma Traders" }, via: "smara" } as Record<string, unknown>,
  skills_roots: [],
  computer: { enabled: false, expires: null },
  agents: {
    roster: [
      { id: "smara", name: "Smara", role: "Manager", icon: "S", instructions: "You are the owner's manager and first point of contact.", preset: true, voice: "ishita", voice_gender: "female" },
      { id: "meera", name: "Meera", role: "Mail handler", icon: "📧", instructions: "You read the shop's inbox every morning, sort what matters and draft replies. Never send without asking.\n\nStanding rules from the owner:\n- Always cc the owner on replies to GST officers.", preset: false },
      { id: "kiran", name: "Kiran", role: "Accounts", icon: "📒", instructions: "", preset: true, voice: "anand", voice_gender: "male" },
      { id: "rohan", name: "Rohan", role: "Dues", icon: "🔔", instructions: "", preset: true, voice: "rahul", voice_gender: "male" },
      { id: "scout", name: "Scout", role: "Web tasks", icon: "🧭", instructions: "", preset: true },
      { id: "nisha", name: "Nisha", role: "Documents", icon: "📄", instructions: "", preset: true },
    ],
    default: "smara",
    assignments: { "t-dues": "rohan", "t-tally": "kiran", "t-long": "scout" },
    voices: { female: ["ishita", "priya", "neha", "shreya"], male: ["shubh", "ratan", "rahul", "anand"] },
  },
};

const threads = [
  { id: "t-tally", name: "Who owes the most this month", preview: "Who owes the most this month", updatedAt: nowSeconds() - 3600 },
  { id: "t-stock", name: "Stock vs Tally sheet", preview: "Stock vs Tally sheet", updatedAt: nowSeconds() - 86400 },
  { id: "t-dues", name: "Reminder for Sharma Traders", preview: "Reminder for Sharma Traders", updatedAt: nowSeconds() - 7200 },
  { id: "t-plan", name: "October books, three parts", preview: "October books, three parts", updatedAt: nowSeconds() - 600 },
  { id: "t-offer", name: "October sales summary", preview: "October sales summary", updatedAt: nowSeconds() - 300 },
  { id: "t-long", name: "Price comparison, 150 rounds", preview: "Price comparison, 150 rounds", updatedAt: nowSeconds() - 120 },
];

const planResult = { content: [{ type: "text", text: JSON.stringify({ plan_id: "plan-demo", title: "October books", parts: 4 }) }] };
const cmd = (n: number, command: string) => ({ id: `o${n}`, type: "commandExecution", command, cwd: WORKSPACE, status: "completed", exitCode: 0, durationMs: 900, aggregatedOutput: "ok" });
/** A long working chat (about 600 rows) to measure how the window copes with a big transcript. */
const longTurns = () => Array.from({ length: 150 }, (_, n) => ({ id: `long-${n}`, status: "completed", items: [
  { id: `lu${n}`, type: "userMessage", content: [{ type: "text", text: `Round ${n + 1}: compare the price of item ${n + 1} across the three supplier sheets.` }] },
  cmd(n * 10, `python compare.py --item ${n + 1}`),
  { id: `lc${n}`, type: "commandExecution", command: `Get-Content supplier_${n % 3}.csv | Select-String "item ${n + 1}"`, cwd: WORKSPACE, status: "completed", exitCode: 0, durationMs: 300, aggregatedOutput: "row 1\nrow 2\nrow 3" },
  { id: `la${n}`, type: "agentMessage", text: `**Item ${n + 1}**: cheapest at supplier ${["A", "B", "C"][n % 3]}.\n\n| Supplier | Price |\n|---|---|\n| A | ${100 + n} |\n| B | ${101 + n} |\n| C | ${99 + n} |\n\n- Check delivery charges before ordering.\n- Prices include GST.` },
] }));
/** What a background task's own saved conversation looks like: the engine's prompt, then each step it took. */
const taskTurns = () => [{ id: "turn-task", status: "completed", items: [
  { id: "tu", type: "userMessage", content: [{ type: "text", text: '{"task":{}}' }] },
  { id: "t1", type: "mcpToolCall", server: "playwright", tool: "browser_navigate", status: "completed", arguments: { url: "https://services.gst.gov.in" }, result: { content: [] } },
  { id: "t2", type: "mcpToolCall", server: "playwright", tool: "browser_click", status: "completed", arguments: { element: "Returns Dashboard" }, result: { content: [] } },
  { id: "ta", type: "agentMessage", text: "I am on the returns page and will download the October statement next." },
  { id: "t3", type: "commandExecution", command: "python read_purchases.py", cwd: WORKSPACE, status: "completed", exitCode: 0, durationMs: 900, aggregatedOutput: "212 invoices" },
] }];
const turnsFor = (id: string) => id.startsWith("task-") ? taskTurns() : id === "t-long" ? longTurns() : id === "t-plan" ? [{ id: "turn-p", status: "completed", items: [
  { id: "pu", type: "userMessage", content: [{ type: "text", text: "Do my October books: total sales, total purchases, and tell me the difference." }] },
  { id: "pj", type: "mcpToolCall", server: "smara_team", tool: "job_plan", status: "completed", arguments: {}, result: planResult },
  { id: "pa", type: "agentMessage", text: "I have started the plan. You can follow each part below." },
] }] : id === "t-offer" ? [{ id: "turn-o", status: "completed", items: [
  { id: "ou", type: "userMessage", content: [{ type: "text", text: "Summarise sales_oct.csv by category into summary_oct.md." }] },
  cmd(1, "Get-Content sales_oct.csv"), cmd(2, "Group-Object category"), cmd(3, "Set-Content summary_oct.md"), cmd(4, "Get-Content summary_oct.md"),
  { id: "oa", type: "agentMessage", text: "Done. **Grand total: 3,300** (Grocery 2,000, Dairy 1,000, Snacks 300)." },
] }] : id === "t-stock" ? [{
  id: "turn-3", status: "completed",
  items: [
    { id: "u3", type: "userMessage", content: [{ type: "text", text: "Compare the stock sheet with the Tally export." }] },
    { id: "a3", type: "agentMessage", text: "Three rows differ: Gupta Kirana (4 units), Verma and Sons (2 units), and one duplicate line in the stock sheet." },
  ],
}] : id === "t-tally" ? [{
  id: "turn-1", status: "completed",
  items: [
    { id: "u1", type: "userMessage", content: [{ type: "text", text: "Read the Tally export and tell me who owes the most." }] },
    { id: "c1", type: "commandExecution", command: "python read_tally.py Tally_export.xlsx", cwd: WORKSPACE, status: "completed", exitCode: 0, durationMs: 3200, aggregatedOutput: "Loaded 42 rows\nTotal outstanding: 4,37,201" },
    { id: "c2", type: "commandExecution", command: "python group_by_party.py", cwd: WORKSPACE, status: "completed", exitCode: 0, durationMs: 740, aggregatedOutput: "Sharma Traders 1,20,000\nGupta Kirana 84,500" },
    { id: "c3", type: "commandExecution", command: "python check_dates.py --overdue", cwd: WORKSPACE, status: "failed", exitCode: 1, durationMs: 410, aggregatedOutput: "KeyError: 'due_date'" },
    { id: "a1", type: "agentMessage", text: "**Sharma Traders** owes the most: ₹1,20,000, of which ₹45,000 is more than 30 days late.\n\nGupta Kirana follows with ₹84,500. I could not read the due dates for one sheet, so that total may change." },
  ],
}] : [{
  id: "turn-2", status: "completed",
  items: [
    { id: "u2", type: "userMessage", content: [{ type: "text", text: "Draft a reminder for Sharma Traders." }] },
    { id: "a2", type: "agentMessage", text: "Namaste Sharma ji, ₹45,000 from the invoice of 3 Oct is pending. Could you share a payment date? Thank you." },
  ],
}];

/** ?steps=1: the turn first takes a few tool steps (most of turnMs), so Talk's "on it" and progress lines can be heard. */
const withSteps = new URLSearchParams(window.location.search).has("steps");
let steered = "";
/** Preview of a working turn: starts, streams an answer in small pieces, and ends (see ?live=1). */
function streamAnswer(threadId: string) {
  const turn = { id: `turn-${threadId}-${++sentCount}` }, itemId = `live-${threadId}-${sentCount}`, send = (method: string, params: Record<string, unknown>) =>
    emit("native-runtime-event", { generation: "preview-1", message: { method, params: { threadId, ...params } } });
  const stepping = withSteps ? Math.floor(turnMs * 0.8) : 0;
  setTimeout(() => send("turn/started", { turn }), 100);
  if (withSteps) ["table_calc", "doc_read", "crm_list", "doc_read"].forEach((tool, index, all) => setTimeout(() => {
    const item = { id: `step-${sentCount}-${index}`, type: "mcpToolCall", server: "smara", tool, arguments: {}, status: "completed", result: { content: [{ type: "text", text: "ok" }] } };
    send("item/started", { item: { ...item, status: "inProgress" } }); send("item/completed", { item });
  }, 200 + index * Math.floor(stepping / all.length)));
  setTimeout(() => {
    send("item/started", { item: { id: itemId, type: "agentMessage", text: "" } });
    const words = (withSteps ? "Here is what I found. The cheapest supplier is B at 101, and delivery is free above 5,000. " : "Here is what I found. The cheapest supplier for this item is B at 101, and delivery is free above 5,000. ".repeat(40)).split(" ");
    const every = Math.max(10, Math.floor((turnMs - stepping) / words.length));
    let at = 0, full = "";
    const timer = setInterval(() => {
      const piece = words[at++] + " ";
      full += piece;
      send("item/agentMessage/delta", { itemId, delta: piece });
      if (at >= words.length && steered) {            // something the owner added mid-way is answered in the same turn
        const extra = ` Also done: ${steered}`; steered = ""; full += extra;
        send("item/agentMessage/delta", { itemId, delta: extra });
      }
      if (at >= words.length) {
        clearInterval(timer);
        send("item/completed", { item: { id: itemId, type: "agentMessage", text: full } });
        send("turn/completed", { turn: { id: turn.id, status: "completed" } });
      }
    }, every);
  }, 120 + stepping);
}

function response(method: string, params: Record<string, unknown>): unknown {
  switch (method) {
    case "initialize": return { serverInfo: { name: "preview" } };
    case "thread/list": return { data: threads, nextCursor: null };
    case "thread/read":
    case "thread/resume": {
      const id = String(params.threadId ?? "t-tally");
      return { thread: { id, cwd: WORKSPACE, turns: turnsFor(id) } };
    }
    case "thread/start": return { thread: { id: "t-new", name: null, preview: "" } };
    case "windowsSandbox/readiness": return { status: "ready" };
    case "turn/start": {                                          // the message is echoed back, as the engine does
      setTimeout(() => emit("native-runtime-event", { generation: "preview-1", message: { method: "item/completed",
        params: { threadId: params.threadId, item: { id: `sent-${++sentCount}`, type: "userMessage", content: params.input } } } }), 50);
      if (live) streamAnswer(String(params.threadId));
      return { turn: { id: "turn-live", status: "inProgress" } };
    }
    case "turn/steer": {                                           // added to the running turn, and echoed back like a message
      const input = params.input as Array<{ type: string; text?: string }>;
      steered = input?.map(part => part.text ?? "").join(" ").trim() ?? "";
      setTimeout(() => emit("native-runtime-event", { generation: "preview-1", message: { method: "item/completed",
        params: { threadId: params.threadId, item: { id: `steer-${++sentCount}`, type: "userMessage", content: input } } } }), 50);
      return {};
    }
    default: return {};
  }
}

export async function invoke<T = unknown>(command: string, args: Record<string, unknown> = {}): Promise<T> {
  if (command.startsWith("plugin:updater") || command.startsWith("plugin:process")) return null as T;   // the preview never has an update
  switch (command) {
    case "native_status": return { built: true, windowsTerminalBuild: true, sourceOwned: true } as T;
    case "native_start": return { generation: "preview-1", sourceOwned: true } as T;
    case "native_stop": return undefined as T;
    case "native_startup_settings": return setup as T;
    case "native_send": {
      const message = args.message as { id?: number | string; method?: string; params?: Record<string, unknown> };
      if (message?.id !== undefined && message.method) {
        const result = response(message.method, message.params ?? {});
        setTimeout(() => emit("native-runtime-event", { generation: args.generation, message: { id: message.id, result } }), 5);
        if (message.method === "thread/resume" && message.params?.threadId === "t-tally") setTimeout(() => emit("native-runtime-event", { generation: args.generation, message: {
          id: "preview-ask-1", method: "mcpServer/elicitation/request", params: { threadId: message.params?.threadId, turnId: "turn-live", serverName: "playwright", mode: "form",
            message: "Allow the smara_computer MCP server to run tool \"computer_request_access\"?", requestedSchema: { type: "object", properties: {} },
            _meta: { codex_approval_kind: "mcp_tool_call", tool_name: "computer_request_access",
              tool_params: { apps: ["Chrome", "TallyPrime"], minutes: 30, reason: "Open your LinkedIn in Chrome to check notifications and messages." } } } } }), 600);
      }
      return undefined as T;
    }
    case "computer_bar_state": case "computer_bar_pause": case "computer_bar_stop":
      return { active: true, paused: command === "computer_bar_pause" && args.paused === true, until: Date.now() / 1000 + 1500, app: "tallyprime.exe",
        title: "Gateway of Tally", action: "press_key", last_ts: Date.now() / 1000, hotkey: "Ctrl+Alt+Esc", hotkey_ok: true } as T;
    case "native_manage": {
      const request = (args.request ?? {}) as Record<string, unknown>;
      if (request.operation === "audit") return auditPreview(request) as T;
      if (request.operation === "voice") return voicePreview((request.voice ?? {}) as Record<string, unknown>) as T;
      if (request.operation === "computer_control") return { selected: computerOn ? { expires: nowSeconds() + 24 * 60, scope: "apps", target: { title: "Chrome, TallyPrime" } } : null,
        targets: [], detail: "", control: { paused: false }, apps: [], known_apps: {}, hotkey: "Ctrl+Alt+Esc" } as T;
      if (request.operation === "agents" && (request.action === "skills" || request.action === "forget_skill")) return { skills: request.agent_id === "meera" && request.action === "skills" ? [
        { name: "Morning inbox triage", when: "Every morning, or when the owner says check my mail", steps: 5, version: 2, uses: 14,
          steps_text: ["Open the shop inbox in the owner's browser", "List mail since yesterday 6 pm", "Mark GST, bank and supplier mail as important",
            "Draft replies for the important ones in the owner's tone", "Report: important mail, drafts ready, anything needing the owner"],
          checks: ["Nothing was sent", "Every draft names who it is for"], output: "A short report in chat", never: ["Send, delete or archive mail"], updated: nowSeconds() - 7200 }] : [] } as T;
      if (request.operation === "agents" && request.action === "skills_learned") return { learned: [
        { agent_id: "smara", agent_name: "Smara", name: "Monthly GST summary", when: "Every month, or when the owner asks for the GST summary", steps: ["Open the sales and purchase files", "Total each by GST rate", "Write the summary sheet", "Tell the owner the amount to pay"], version: 2, uses: 6, successes: 5, updated: nowSeconds() - 3600, last_used: nowSeconds() - 600 },
        { agent_id: "meera", agent_name: "Meera", name: "Morning inbox triage", when: "Every morning", steps: ["Read mail", "Mark important", "Draft replies"], version: 1, uses: 14, successes: 14, updated: nowSeconds() - 86400, last_used: nowSeconds() - 7200 }] } as T;
      if (request.operation === "agents" && request.action === "skills_match") return { match: null } as T;
      if (request.operation === "agents" && request.action === "skill_success") return {} as T;
      if (request.operation === "agents" && request.action === "list") {
        // Preview: Smara "hires" Zoya a moment after the app opens, so the live sidebar refresh and the New badge show.
        listCalls += 1;
        const zoya = { id: "zoya-1a2b3c", name: "Zoya", role: "Instagram DMs", icon: "💬", instructions: "You draft replies to Instagram DMs about prices. Never send without asking.", preset: false };
        const roster = listCalls >= 2 ? [...setup.agents.roster, zoya] : [...setup.agents.roster];
        return { agents: { ...setup.agents, roster: roster.map(agent => ({ ...agent })) } } as T;
      }
      if (request.operation === "background") return { startup: false, service: { running: true }, detail: "", schedules: [
        { id: "r1", name: "Meera: Read the inbox and draft replies", enabled: 1, runs: 3, max_runs: 30, due: nowSeconds() + 3600 * 15, interval: 86400,
          spec: { agent_id: "meera" }, goal_state: "completed", detail: "" }] } as T;
      if (request.operation === "goals") return goalsPreview((request.goal ?? {}) as Record<string, unknown>) as T;
      if (request.operation === "hosted_memory") return { connected: true, shop: "Sharma Traders", enabled: request.action === "set" ? request.enabled === true : false } as T;
      if (request.operation === "connectors") return connectorsPreview(request) as T;
      if (request.operation === "teach") return teachPreview(request) as T;
      if (request.operation === "hire" && request.action === "list") { await new Promise(done => setTimeout(done, 1500)); return { hire: hireCatalog } as T; }  // slow on purpose: the page must say it is loading
      if (request.operation === "hire") return { agents: setup.agents } as T;
      if (request.operation === "client_desk") return clientDeskPreview(request) as T;
      if (request.operation === "hosted_login") return loginPreview(String(request.action)) as T;
      if (request.operation === "hosted_approvals") return hostedPreview(request) as T;
      return setup as T;
    }
    case "native_save_picture": {
      const path = `Smara pictures/picture-preview-${savedPictures.size + 1}.jpg`;
      savedPictures.set(`${WORKSPACE}/${path}`, String(args.picture));
      return path as T;
    }
    case "native_preview_file": return { data_url: savedPictures.get(String(args.path)) ?? null } as T;
    case "native_project_files": return {
      path: "", truncated: false,
      entries: [
        { name: "Bills", path: "Bills", directory: true, size: 0 },
        { name: "Tally_export.xlsx", path: "Tally_export.xlsx", directory: false, size: 48213 },
        { name: "Sharma_statement.pdf", path: "Sharma_statement.pdf", directory: false, size: 120540 },
      ],
    } as T;
    case "bridge_state": return {
      paired: true, running: true, paused: false, shop: "Demo Shop", server: "https://ai.syntarus.com/smara",
      now: nowSeconds(), status: { online: true, last_poll_at: nowSeconds() - 8 },
    } as T;
    default: return {} as T;
  }
}

// Sample Activity log for the preview (Settings > Activity log).
const now = Date.now() / 1000;
const auditRows = [
  { id: "a6", ts: now - 20, source: "bridge", task: "j1", kind: "browser", action: "download", target: '[4] link "Download GSTR-2B"', detail: null, outcome: "ok", approval: "", screenshot: "shots/demo.jpg" },
  { id: "a5", ts: now - 60, source: "desktop", task: "t1", kind: "approval", action: "approved", target: "playwright", detail: null, outcome: "", approval: "owner", screenshot: "" },
  { id: "a4", ts: now - 70, source: "desktop", task: "t1", kind: "browser", action: "browser_click", target: "element=Search", detail: null, outcome: "completed ok", approval: "", screenshot: "" },
  { id: "a3", ts: now - 300, source: "desktop", task: "t2", kind: "computer", action: "computer_act", target: "window_id=TallyPrime", detail: null, outcome: "completed typed 3 characters", approval: "", screenshot: "" },
  { id: "a2", ts: now - 400, source: "bridge", task: "j0", kind: "browser", action: "fill", target: '[7] textbox "GSTIN"', detail: null, outcome: "error: the owner paused Smara in the browser (Stop button)", approval: "", screenshot: "" },
  { id: "a1", ts: now - 900, source: "bridge", task: "j0", kind: "browser", action: "navigate", target: "https://services.gst.gov.in", detail: null, outcome: "ok", approval: "", screenshot: "" },
];
const tinyImage = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";
function auditPreview(request: Record<string, unknown>) {
  if (request.action === "days") return { days: [{ day: new Date().toISOString().slice(0, 10), entries: auditRows.length, bytes: 2400 }], folder: "C:/Users/owner/AppData/Roaming/Smara/audit", keep_days: 30 };
  if (request.action === "list") return { entries: auditRows };
  if (request.action === "shot") return { png_base64: tinyImage };
  return { deleted: request.day ?? "all", days: [] };
}

// Sample tasks for the preview task board.
const sampleGoal = (id: string, state: string, objective: string, agent: string, detail: string) => ({
  id, state, session_id: `task-${id}`, lease: state === "running" || state === "awaiting_approval" ? "lease" : null, updated: Date.now() / 1000,
  cycles: 2, requests: 5, token_estimate: 12000, detail,
  checkpoint: { summary: "Read the October purchase register (212 invoices).", next_step: "Open the GSTR-2B download page." },
  spec: { objective, success_criteria: "A sheet of mismatches", workspace: "C:/Users/owner/Documents/Sharma Traders", profile_id: "glm", sandbox: "read-only",
    agent_id: agent, use_apps: agent === "kiran", max_cycles: 8, max_requests: 30, max_token_estimate: 500000 } });
const planGoal = (id: string, state: string, title: string, after: string[], answer = false) => { const g = sampleGoal(id, state, title, "", state === "running" ? "Reading the file" : ""); g.spec = { ...g.spec, plan: "plan-demo", plan_title: "October books", part_title: title, answer, after } as typeof g.spec; return g; };
const planGoals = [
  planGoal("p1", "completed", "Total October sales", []), planGoal("p2", "running", "Total October purchases", []),
  planGoal("p3", "queued", "Work out the difference", ["p1", "p2"]), planGoal("p4", "queued", "Put it together", ["p3"], true),
];
const sampleGoals = [
  sampleGoal("t1", "awaiting_approval", "Download the GSTR-2B for October from the GST portal and compare it with the purchase register", "scout", "Finished browser click"),
  sampleGoal("t2", "running", "Post the day book totals from Tally into the monthly Excel summary", "kiran", "Started computer act"),
  sampleGoal("t3", "queued", "Draft payment reminders for dues older than 60 days", "rohan", ""),
  sampleGoal("t4", "completed", "Read the three bank statement PDFs and list failed rows", "nisha", "Accepted by user"),
];
let goalListCalls = 0;
function goalsPreview(goal: Record<string, unknown>) {
  if (goal.action === "get") {
    const found = [...sampleGoals, ...planGoals].find(item => item.id === goal.id) ?? sampleGoals[0];
    return { ...found, events: [{ seq: 1, kind: "activity", created: 0, body: { summary: "Starting cycle 2 of 8" } }, { seq: 2, kind: "activity", created: 0, body: { summary: found.detail || "Queued" } }],
      approvals: found.state === "awaiting_approval" ? [{ id: "r1", method: "mcpServer/elicitation/request", params: { mode: "form", serverName: "playwright",
        message: "Allow the playwright tool browser_click: Download GSTR-2B (JSON)?", requestedSchema: { type: "object", properties: {} }, _meta: { codex_approval_kind: "mcp_tool_call" } } }] : [] };
  }
  // Preview only: the third time the board is read, Kiran's running job finishes, so the "finished" note can be seen.
  goalListCalls += 1;
  const goals = goalListCalls >= 3 ? sampleGoals.map(item => item.state === "running" ? { ...item, state: "ready_for_review", lease: null, checkpoint: { ...item.checkpoint, summary: "Posted the day book totals: Rs 4,52,300 sales for October." } } : item) : sampleGoals;
  return { goals: [...goals, ...planGoals], service: { running: true }, max_parallel: 3, parallel_limit: 4,
    input: { holder: "h", label: "Kiran: Post the day book totals", task: "t2", pid: 1, until: Date.now() / 1000 + 15 } };
}

// Sample hosted (Telegram) approvals for the preview inbox.
function hostedPreview(request: Record<string, unknown>) {
  const status = { connected: true, shop: "Sharma Traders", server: "https://ai.syntarus.com/smara" };
  if (request.action === "decide") return { outcome: "done" };
  if (request.action !== "list") return status;
  return { ...status, approvals: [
    { id: "aaaaaaaa-1111-2222-3333-444444444444", tool: "browser_step", card: "Smara wants to click the “File return” button on services.gst.gov.in/returns (Returns Dashboard).\n\nApprove?",
      step: { action: "click", ref: "41" }, site_choice: true, asked_at: new Date(Date.now() - 120000).toISOString() },
    { id: "bbbbbbbb-1111-2222-3333-444444444444", tool: "pc_files", card: "Save this file on your PC (Smara Shared folder)?\n\nreports/october-dues.csv",
      step: { action: "write", path: "reports/october-dues.csv" }, site_choice: false, asked_at: new Date(Date.now() - 20000).toISOString() },
  ] };
}


// Sign-in mock: Sign in -> waiting (code + links) -> after two polls "asked" -> next poll approved.
let loginStep = -1;
// `?new` in the preview address shows what someone new sees: not signed in and no model, so the welcome sign-in comes first.
const NEW_PERSON = typeof location !== "undefined" && new URLSearchParams(location.search).has("new");
const SMARA_MODEL = { id: "smara", label: "Smara (included)", provider: "smara", base_url: "https://ai.syntarus.com/munim/bridge/llm/v1", model: "smara",
  auth_header: "authorization", credential_name: "SMARA_MODEL_SMARA_API_KEY", updated_at: "", context_window: 131072 };
if (NEW_PERSON) {
  setup.profiles = [];
  setup.preferences.active_model = "";
  setup.memory = { ...setup.memory, account: { signed_in: false, on: false, shop: "" }, via: "" };
} else if (typeof location !== "undefined" && new URLSearchParams(location.search).has("simple")) {
  setup.profiles = [SMARA_MODEL];                       // `?simple`: someone who only uses Smara's own model
  setup.preferences.active_model = "smara";
} else setup.profiles = [SMARA_MODEL, ...setup.profiles];
function loginPreview(action: string) {
  const base = { signed_in: false, partial: false, waiting: false, shop: "", server: "https://ai.syntarus.com/munim", code: "", message: "", links: {}, expires_at: 0 };
  if (action === "start") loginStep = 0;
  if (action === "cancel" || action === "sign_out") loginStep = action === "sign_out" ? -2 : -1;
  if (action === "poll" && loginStep >= 0) loginStep += 1;
  if (loginStep === -2 || loginStep === -1) return { ...base, state: "none" };
  if (loginStep >= 0 && loginStep < 4) return { ...base, waiting: true, code: "K7QM-4TNP", message: "login K7QM-4TNP", expires_at: Date.now() / 1000 + 540,
    links: { telegram: "https://t.me/SmaraBot?start=login_K7QM-4TNP", whatsapp: "https://wa.me/919876543210?text=login%20K7QM-4TNP" }, state: loginStep >= 2 ? "asked" : "pending" };
  if (NEW_PERSON && !setup.profiles.length) {          // what the engine does on approval: Smara's model and memory are ready
    setup.profiles = [SMARA_MODEL];
    setup.preferences.active_model = "smara";
    setup.memory = { ...setup.memory, account: { signed_in: true, on: true, shop: "Sharma Traders" }, via: "smara" };
  }
  return { ...base, signed_in: true, shop: "Sharma Traders", state: "approved" };
}

// Connectors mock: in-memory list.
const connectorStore: Array<Record<string, unknown>> = [{ id: "gmail", label: "Gmail", kind: "http", url: "https://mail.example.com/mcp", command: "", args: [], enabled: true, has_token: true, env_names: [] }];
function connectorsPreview(request: Record<string, unknown>) {
  if (request.action === "save") connectorStore.push({ id: String(request.label).toLowerCase().replace(/\W+/g, "_"), label: request.label, kind: request.kind, url: request.url ?? "", command: request.command ?? "", args: request.args ?? [], enabled: true, has_token: !!request.token, env_names: [] });
  const shops = request.action === "add_zepto" ? [["zepto", "Zepto", "https://mcp.zepto.co.in/mcp"]] : request.action === "add_swiggy" ? [["swiggy_food", "Swiggy Food", "https://mcp.swiggy.com/food"], ["swiggy_instamart", "Swiggy Instamart", "https://mcp.swiggy.com/im"]] : [];
  for (const [id, label, url] of shops) connectorStore.push({ id, label, kind: "http", url, command: "", args: [], enabled: true, has_token: false, env_names: [], sign_in: true });
  if (request.action === "remove") { const i = connectorStore.findIndex(c => c.id === request.id); if (i >= 0) connectorStore.splice(i, 1); }
  if (request.action === "toggle") for (const c of connectorStore) if (c.id === request.id) c.enabled = request.enabled === true;
  return { connectors: connectorStore.map(c => ({ ...c })), limit: 12 };
}

// Teach mock: a recording that grows a step per status call, then stops.
const teachSteps = ["Open example.com/orders", "Click the button “Export”", "Choose “October” in “Month”", "Click the button “Download”"];
let teachState = { state: "idle", count: 0, started: "" };
function teachPreview(request: Record<string, unknown>) {
  if (request.action === "start") teachState = { state: "recording", count: 1, started: String(request.url) };
  else if (request.action === "status" && teachState.state === "recording") teachState.count = Math.min(teachSteps.length, teachState.count + 1);
  else if (request.action === "stop") teachState.state = "stopped";
  else if (request.action === "discard") teachState = { state: "idle", count: 0, started: "" };
  const steps = teachSteps.slice(0, teachState.count).map((text, n) => ({ n, text }));
  return { state: teachState.state, detail: "", start_url: teachState.started, steps, count: steps.length, lesson: request.action === "lesson" ? "Kiran, I just showed you how I do a job…" : undefined };
}

// The updater plugin imports these from @tauri-apps/api/core; the preview has no updater, so plain stand-ins are enough.
export class Resource { constructor(public rid = 0) {} async close() {} }
export class Channel<T = unknown> { id = 0; onmessage: (message: T) => void = () => undefined; }

/** Client desk window, made-up firm: ?desk=empty shows it before anyone is hired. Buttons change the sample so the clicks can be seen. */
const deskNames = ["Banas Agro", "Vinayak Foods", "Kaveri Textiles", "Nilgiri Traders", "Saraswati Pharma", "Ganga Steels", "Indus Prints", "Moti Dairy"];
const deskCard = "Every morning after the check:\n1. Find clients whose fee bill is past due\n2. OUTWARD: email each one the fee reminder (fixed text below)\n\nAt most 10 a run, 10 a day, bills up to \u20b925,000.\nAnything new (a new address, a bigger bill) stops and asks you.\nNever covered: money, passwords or codes, banking, deleting your files.";
const deskState = {
  routines: [
    { id: "r-fee", name: "Fee reminders", state: "draft", when: "Every morning after the check", card: deskCard, card_hash: "h1", system: false, runs: [] },
    { id: "r-docs", name: "Document requests", state: "active", when: "Mondays at 10:00", card: deskCard.replace("fee bill is past due", "documents are still to come"), card_hash: "h2", system: false,
      runs: [{ occurrence: "2026-12-21T10:00", state: "done", done: 6, asked: 1, failed: 0, summary: "6 sent, 1 asked you", skipped_occurrences: 0 }] },
  ] as Array<Record<string, unknown>>,
  waiting: [
    ...deskNames.slice(0, 5).map((name, n) => ({ id: `w${n}`, kind: "fee_overdue", client: name, channel: "email", to: `accounts${n}@example.com`,
      subject: `Fee reminder: bill FY-${101 + n}`, why: n === 1 ? "The bill is \u20b985,000, over the routine's \u20b925,000 limit" : "No routine covers this yet",
      text: `Dear ${name},\n\nThis is a gentle reminder that bill FY-${101 + n} is past due. Please let us know if you need a copy.\n\nRegards` })),
    ...deskNames.slice(5).map((name, n) => ({ id: `d${n}`, kind: "docs_missing", client: name, channel: n ? "email" : "whatsapp", to: n ? `office${n}@example.com` : "98xxxxxx12",
      subject: "Documents for GSTR-3B", why: "No routine covers this yet", text: "Please send the purchase bills for this month." })),
  ] as Array<Record<string, unknown>>,
};
// Made-up sales data for the preview's Pipeline and client pages.
const isoIn = (days: number) => new Date(Date.now() + days * 86400000).toLocaleDateString("en-CA");
const step = (kind: string, days: number, purpose: string, at_time = "") => ({ kind, due: isoIn(days), purpose, at_time });
const dealRow = (client: string, name: string, stage: string, value: number, chance: number, extra: Record<string, unknown> = {}) =>
  ({ client, name, title: "Enquiry", stage, value, chance, why: [`at "${stage}"`], quiet_days: 0, stale: false, overdue: false, origin: "website", next: null, plan: null, ...extra });
const sampleDeals = [
  dealRow("c1", "Asha Traders", "negotiation", 180000, 85, { next: step("meeting", 1, "Agree the price", "11:00") }),
  dealRow("c2", "Nimbus Studio", "proposal", 95000, 65, { plan: { plan: "quote", next_on: isoIn(2) } }),
  dealRow("c3", "Ravi Kumar", "qualified", 40000, 55, { next: step("call", 0, "Call about their enquiry") }),
  dealRow("c4", "Lotus Clinic", "contacted", 60000, 20, { stale: true, quiet_days: 9 }),
  dealRow("c5", "Meera Shah", "new", 0, 10, { origin: "email", plan: { plan: "new_enquiry", next_on: isoIn(0) } }),
];
let sampleStage = "proposal";
const sampleClient = () => ({
  id: "c2", kind: "lead", name: "Nimbus Studio", city: "Pune", stage: sampleStage, origin: "website", chance: 65, why: ['at "Quotation sent"', "replied this week"],
  contacts: [{ id: "k1", name: "Nimbus Studio", phone: "9000012345", email: "hello@nimbus.example", opted_out: 0 }],
  deal: { title: "Enquiry", stage: sampleStage, value: 95000 },
  open_follow_ups: [{ id: "f1", ...step("meeting", 3, "Walk through the design", "16:00") }],
  plan: { plan: "quote", step: 0, next_on: isoIn(2) },
  quotes: [{ number: "Q-2612-004", date: isoIn(-1), valid_until: isoIn(14), total: 95000, state: "sent" }], invoices: [],
  timeline: [{ at: Date.now() / 1000 - 3600, kind: "reply", text: "Looks good, can we meet this week?" },
    { at: Date.now() / 1000 - 86400, kind: "message", text: "Quotation Q-2612-004 from Demo Firm (email)" },
    { at: Date.now() / 1000 - 86400, kind: "stage", text: "Stage: Quotation sent" },
    { at: Date.now() / 1000 - 3 * 86400, kind: "note", text: "Website enquiry: we need a new website with a booking page." }],
});
let sampleSettings = { read_email: false, inbox_error: "", auto_plans: true };
const samplePipeline = () => ({
  today: [
    { client: "c3", name: "Ravi Kumar", follow_up: "f3", kind: "call", what: "Call about their enquiry", due: isoIn(0), at: "", late: false, worth: 22000, chance: 55 },
    { client: "c4", name: "Lotus Clinic", follow_up: "", kind: "stale", what: 'Quiet for 9 days at "Contacted"', due: isoIn(0), at: "", late: false, worth: 12000, chance: 20 },
    { client: "c1", name: "Asha Traders", follow_up: "f4", kind: "task", what: "Answer their email: Re: our price", due: isoIn(-1), at: "", late: true, worth: 153000, chance: 85 },
  ],
  deals: sampleDeals,
  stages: ["new", "contacted", "qualified", "proposal", "negotiation"].map(stage => {
    const here = sampleDeals.filter(d => d.stage === stage);
    return { stage, title: stage, count: here.length, value: here.reduce((n, d) => n + d.value, 0), weighted: 0 };
  }),
  totals: { open: 5, value: 375000, weighted: 241000, won_30_days: { count: 3, value: 210000 }, lost_30_days: { count: 1, value: 25000 }, win_rate_30_days: 75 },
  settings: sampleSettings,
  duplicates: [{ keep: { id: "c4", name: "Lotus Clinic", city: "Pune", kind: "lead" }, other: { id: "c9", name: "Lotus Clinic and Care", city: "Pune", kind: "lead" }, why: "same mobile number" }],
});

function clientDeskPreview(request: Record<string, unknown>) {
  if (new URLSearchParams(window.location.search).get("desk") === "empty") return { employee: null, today: null, pipeline: null, routines: [], waiting: [] };
  if (request.action === "clients") {
    const query = String(request.query ?? "").toLowerCase();
    return { clients: sampleDeals.filter(d => d.name.toLowerCase().includes(query)).map(d => ({ id: d.client, kind: "lead", name: d.name, city: "Pune", stage: d.stage,
      contact: { phone: "9000012345", email: "" } })) };
  }
  if (request.action === "move") sampleStage = String(request.stage);
  if (request.action === "preview") return { preview: { client: "c2", template: request.template, to: "hello@nimbus.example", channel: "email",
    subject: "Your quotation Q-2612-004", check: "x", attachment: "", already: "",
    text: "Dear Nimbus Studio,\n\nDid you get a chance to look at our quotation Q-2612-004 for ₹95,000? We are happy to answer any question.\n\nRegards,\nDemo Firm" } };
  if (request.action === "send") return { state: "sent", detail: "" };
  if (request.action === "settings") { sampleSettings = { ...sampleSettings, ...(request as Partial<typeof sampleSettings>) }; return { ok: true }; }
  if (["client", "move", "add_lead", "activity", "done", "note", "stop_plan", "quote", "quote_answer"].includes(String(request.action))) return { client: sampleClient() };
  const routine = deskState.routines.find(r => r.id === request.routine_id);
  if (request.action === "approve" && routine) routine.state = "active";
  if (request.action === "pause" && routine) routine.state = "paused";
  if (request.action === "resume" && routine) routine.state = "active";
  if (request.action === "stop" && routine) routine.state = "revoked";
  if (request.action === "answer") deskState.waiting = deskState.waiting.filter(item => item.id !== request.ask_id);
  if (request.action === "check_now") return { report: "Checked 51 clients.\n35 filings due this week, 70 documents still to come.\n8 messages wait for you; 6 sent by your routines." };
  return { employee: { id: "dev", name: "Dev" }, routines: deskState.routines, waiting: deskState.waiting, pipeline: samplePipeline(),
    today: { summary: { clients: 51, leads: 0, follow_ups_due: 1, filings_this_week: 35, filings_overdue: 2, documents_missing: 70, fees_overdue: 187875, conflicts: 1, unknown_sends: 0 },
      messages: [{ id: "m1", kind: "docs_missing", recipient: "office1@example.com", subject: "Documents for GSTR-3B", state: "sent", detail: "", channel: "email" },
        { id: "m2", kind: "fee_overdue", recipient: "98xxxxxx34", subject: "Fee reminder: bill FY-090", state: "handed_over", detail: "", channel: "whatsapp" }] } };
}

const HEARD = ["Is mahine sabse zyada paisa kis customer ka baaki hai?", "Aur Gupta Kirana ka bhi bata do."];
let heardCount = 0;
/** Everything the preview was asked to say, for checking from the browser: window.smaraSaid. */
const said: Array<{ text: string; voice: string; format: string; at: number }> = [];
if (typeof window !== "undefined") (window as unknown as { smaraSaid: typeof said }).smaraSaid = said;
/** Voice in the preview: fixed sentences come back as "what you said", and speech is a short soft tone per clip. */
/** Every clip the preview was asked to turn into text, for checking from the browser: window.smaraHeardClips. */
const clips: Array<{ mime: string; bytes: number; seconds: number; at: number }> = [];
if (typeof window !== "undefined") (window as unknown as { smaraHeardClips: typeof clips }).smaraHeardClips = clips;
async function voicePreview(voice: Record<string, unknown>): Promise<unknown> {
  if (voice.action === "transcribe") {
    const bytes = atob(String(voice.audio ?? "")).length;
    clips.push({ mime: String(voice.mime ?? ""), bytes, seconds: Math.round((bytes - 44) / 32000 * 100) / 100, at: Math.round(performance.now()) });
  }
  await new Promise(done => setTimeout(done, 600));
  if (voice.action === "transcribe") {
    // window.smaraNextHeard scripts the next words heard ("" = only noise), for checking interruptions.
    const scripted = (window as unknown as { smaraNextHeard?: string }).smaraNextHeard;
    if (typeof scripted === "string") { delete (window as unknown as { smaraNextHeard?: string }).smaraNextHeard; return { transcript: scripted, language: "en-IN" }; }
    return { transcript: HEARD[heardCount++ % HEARD.length], language: "hi-IN" };
  }
  if (voice.action === "synthesize") {
    said.push({ text: String(voice.text ?? ""), voice: String(voice.voice ?? ""), format: String(voice.format ?? ""), at: Math.round(performance.now()) });
    return { audio: toneWav(Math.min(2.5, 0.4 + String(voice.text ?? "").length / 120)), mime: "audio/wav" };
  }
  return { configured: true };
}

function toneWav(seconds: number): string {
  const rate = 16000, frames = Math.floor(rate * seconds), bytes = new Uint8Array(44 + frames * 2), view = new DataView(bytes.buffer);
  const text = (at: number, word: string) => [...word].forEach((char, index) => view.setUint8(at + index, char.charCodeAt(0)));
  text(0, "RIFF"); view.setUint32(4, 36 + frames * 2, true); text(8, "WAVE"); text(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
  view.setUint16(22, 1, true); view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  text(36, "data"); view.setUint32(40, frames * 2, true);
  for (let frame = 0; frame < frames; frame++) {
    const fade = Math.min(1, frame / 800, (frames - frame) / 800);
    view.setInt16(44 + frame * 2, Math.round(Math.sin(2 * Math.PI * 330 * frame / rate) * 1800 * fade), true);
  }
  let binary = ""; for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

// Preview only: a pretend microphone that "speaks" for a moment and then goes quiet, so the talk loop can run without a real mic.
if (typeof window !== "undefined" && new URLSearchParams(window.location.search).has("fakemic") && navigator.mediaDevices) {
  // Mics "speak" by themselves until the first words were heard; later ones stay quiet until window.smaraFakeSay() (the
  // owner talking mid-job)
  const open: Array<{ audio: AudioContext; gain: GainNode }> = [];
  const say = (audio: AudioContext, gain: GainNode, after = 0.7) => {
    const now = audio.currentTime + after - 0.7;
    gain.gain.setValueAtTime(0, now); gain.gain.setValueAtTime(0.4, now + 0.7); gain.gain.setValueAtTime(0.05, now + 1.3);
    gain.gain.setValueAtTime(0.4, now + 1.45); gain.gain.setValueAtTime(0, now + 2.3);
  };
  (window as unknown as { smaraFakeSay: () => number }).smaraFakeSay = () => {
    const live = open.filter(item => item.audio.state !== "closed");
    live.forEach(item => say(item.audio, item.gain, 0.2));
    return live.length;
  };
  navigator.mediaDevices.getUserMedia = async () => {
    const audio = new AudioContext(), tone = audio.createOscillator(), gain = audio.createGain(), out = audio.createMediaStreamDestination();
    tone.frequency.value = 220; gain.gain.value = 0;
    if (heardCount === 0) say(audio, gain);
    tone.connect(gain).connect(out); tone.start();
    open.push({ audio, gain });
    out.stream.getTracks().forEach(track => track.addEventListener("ended", () => void audio.close()));
    const stop = out.stream.getTracks()[0].stop.bind(out.stream.getTracks()[0]);
    out.stream.getTracks()[0].stop = () => { stop(); void audio.close(); };
    return out.stream;
  };
}
