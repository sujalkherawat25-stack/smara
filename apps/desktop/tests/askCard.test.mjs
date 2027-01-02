import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import ts from "typescript";
const module = { exports: {} };
const code = ts.transpileModule(readFileSync(new URL("../src/askCard.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
vm.runInNewContext(code, { module, exports: module.exports });
const { askView, uploadWarning, commandWarning, changedFiles, filesText } = module.exports;

test("a browser step reads as a plain question, and outward steps are marked", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "playwright",
    message: "Allow the playwright tool browser_click: “Submit return” button on services.gst.gov.in?" } });
  assert.equal(view.title, "Let Smara click in the browser?");
  assert.match(view.summary, /Submit return/);
  assert.equal(view.risky, true);
  const quiet = askView({ method: "mcpServer/elicitation/request", params: { serverName: "playwright", message: "Allow the playwright tool browser_navigate: https://example.com?" } });
  assert.equal(quiet.title, "Let Smara open a page in the browser?");
  assert.equal(quiet.risky, false);
});

test("replacing the owner's file names both files and promises the copy", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_docs",
    message: 'Allow the smara_docs MCP server to run tool "file_replace"?', _meta: { tool_params: { path: "sales.xlsx", new_version: "sales new.xlsx" } } } });
  assert.equal(view.title, "Replace sales.xlsx?");
  assert.match(view.summary, /sales new\.xlsx[\s\S]*kept as a copy/);
  assert.deepEqual([view.allow, view.deny], ["Replace it", "Keep mine"]);
});

test("a screen step names the button and window, and sending a file is marked", () => {
  const ask = (serverName, smara_summary) => askView({ method: "mcpServer/elicitation/request", params: { serverName,
    message: `Allow the ${serverName} MCP server to run tool "computer_act_confirmed"?`, _meta: { smara_summary } } });
  const upload = ask("smara_computer", "Click the “Open” button in Brave, window “www.instagram.com wants to open”.\nWhy it asks: this chooses a file on this PC and sends it to the website.");
  assert.equal(upload.title, "Let Smara do this on your PC?");
  assert.match(upload.summary, /“Open” button in Brave/);
  assert.equal(upload.risky, true);
  assert.equal(ask("smara_browser", "Click the “Next” button on example.com.").title, "Let Smara do this in the browser?");
  assert.equal(ask("someone_else", "Click anything").title, "Allow this step?");       // only the PC's own tools are trusted to word it
});

test("commands, file changes and access requests each get their own wording", () => {
  const command = askView({ method: "item/commandExecution/requestApproval", params: { command: "python report.py", cwd: "C:/Shop", reason: "Build the report" } });
  assert.equal(command.title, "Run a command on this PC?");
  assert.match(command.summary, /cannot check every effect[\s\S]*Smara's reason: Build the report/);
  assert.match(command.detail, /python report\.py[\s\S]*Folder: C:\/Shop/);
  assert.equal(askView({ method: "item/fileChange/requestApproval", params: {} }).title, "Change files in this project?");
  assert.match(askView({ method: "item/permissions/requestApproval", params: { permissions: { network: {} } } }).summary, /internet access/);
});

test("the card replaces the composer, keeps Stop reachable, and the raw JSON dump is gone", () => {
  const app = readFileSync(new URL("../src/NativeApp.tsx", import.meta.url), "utf8");
  assert.match(app, /mineApprovals\[0\] \? <NativeAskCard/);
  assert.match(app, /aria-label="Stop response" title="Stop this response without answering"/);
  assert.doesNotMatch(app, /JSON\.stringify\(approval\.params, null, 2\)/);
});

test("opening a chat jumps to its newest message without scrolling the window", () => {
  const app = readFileSync(new URL("../src/NativeApp.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(app, /scrollIntoView/);
  assert.match(app, /pane\.scrollTop = pane\.scrollHeight/);
  assert.match(app, /setItems\(\[\]\); stickRef\.current = true;/);
});

test("team changes read as hiring, rules and changes, with the job text to check", () => {
  const hire = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", message: "Allow the smara_team MCP server to run tool \"team_hire\"?",
    _meta: { tool_title: "Hire an employee", tool_params: { name: "Meera", role: "Mail handler", job: "You handle the inbox. Never send without asking." } } } });
  assert.equal(hire.title, "Hire Meera as Mail handler?");
  assert.match(hire.summary, /Never send without asking/);
  assert.equal(hire.kind, "team");
  const rule = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", _meta: { tool_title: "Remember a rule", tool_params: { employee: "Kiran", rule: "Show totals in lakhs." } } } });
  assert.equal(rule.title, "Should Kiran remember this from now on?");
  assert.equal(rule.summary, "Show totals in lakhs.");
  const rename = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", _meta: { tool_title: "Change an employee", tool_params: { employee: "smara", name: "Munshi" } } } });
  assert.equal(rename.title, "Change smara?");
  assert.match(rename.summary, /name → Munshi/);
});

test("a routine asks in plain words with the schedule", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { message: "Allow the smara_team MCP server to run tool \"team_routine\"?", _meta: { tool_name: "team_routine", tool_params: { employee: "Kiran", task: "Check unpaid invoices", every: "day", at: "09:00" } } } });
  assert.equal(view.title, "Let Kiran do this every day at 09:00?");
  assert.equal(view.summary, "Check unpaid invoices");
});

test("a weekly routine on a set day names that day on the card", () => {
  const ask = params => askView({ method: "mcpServer/elicitation/request", params: { message: "Allow the smara_team MCP server to run tool \"team_routine\"?", _meta: { tool_name: "team_routine", tool_params: { employee: "Kiran", task: "Send last week's sales summary", every: "week", at: "09:00", ...params } } } });
  assert.equal(ask({ weekday: "Monday" }).title, "Let Kiran do this every Monday at 09:00?");
  assert.equal(ask({ weekday: "friday", at: "18:30" }).title, "Let Kiran do this every Friday at 18:30?");
  assert.equal(ask({ weekday: "Sun" }).title, "Let Kiran do this every Sunday at 09:00?");
  assert.equal(ask({}).title, "Let Kiran do this every week at 09:00?");
});

test("removing an employee is a risky ask with the name", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { message: "Allow the smara_team MCP server to run tool \"team_remove\"?", _meta: { tool_name: "team_remove", tool_params: { employee: "Zoya" } } } });
  assert.equal(view.title, "Remove Zoya from the team?");
  assert.equal(view.risky, true);
});

test("saving a skill shows the workflow as numbered steps to check", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { message: "Allow the smara_team MCP server to run tool \"skill_save\"?", _meta: { tool_name: "skill_save",
    tool_params: { employee: "kiran", name: "Monthly sales summary", when_to_use: "When asked for a month's sales", steps: ["Read sales_<M>.csv", "Skip cancelled rows"], output: "summary_<M>.md", never: ["Edit the csv"] } } } });
  assert.equal(view.title, "Teach Kiran “Monthly sales summary”?");
  assert.equal(view.summary, "Use when: When asked for a month's sales\n\n1. Read sales_<M>.csv\n2. Skip cancelled rows");
  assert.match(view.detail, /Output: summary_<M>\.md/);
  assert.match(view.detail, /Never: Edit the csv/);
  const forget = askView({ method: "mcpServer/elicitation/request", params: { message: "x", _meta: { tool_name: "skill_forget", tool_params: { employee: "kiran", name: "Monthly sales summary" } } } });
  assert.equal(forget.risky, true);
});

test("asking for app access in chat names the apps, the time and the safety limits", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_computer", message: "Allow the smara_computer MCP server to run tool \"computer_request_access\"?",
    _meta: { tool_name: "computer_request_access", tool_params: { apps: ["chrome", "tally"], minutes: 30, reason: "Open your LinkedIn to check notifications" } } } });
  assert.equal(view.title, "Let Smara use chrome, tally for 30 minutes?");
  assert.equal(view.summary, "Open your LinkedIn to check notifications");
  assert.match(view.detail, /Pause or Stop/);
  assert.match(view.detail, /never types passwords/i);
  assert.equal(view.kind, "computer");
  // The card may also allow screenshots of exactly these apps for the picture model; nothing else offers it.
  assert.deepEqual([...view.pictures], ["chrome", "tally"]);
  const none = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_computer", message: "Allow the smara_computer MCP server to run tool \"computer_request_access\"?",
    _meta: { tool_name: "computer_request_access", tool_params: { minutes: 30 } } } });
  assert.equal(none.pictures, undefined);
  const step = askView({ method: "item/commandExecution/requestApproval", params: { command: "dir" } });
  assert.equal(step.pictures, undefined);
});

test("a watch asks in plain words and says it stays quiet", () => {
  const card = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", message: "Set up a routine", _meta: { tool_name: "team_routine", tool_params: { employee: "Kiran", task: "Check the Gmail inbox", every: "15min", watch_for: "a mail from the GST portal" } } } });
  assert.match(card.title, /watch for a mail from the GST portal/);
  assert.match(card.summary, /Checks every 15 minutes/);
  assert.match(card.detail, /Stays quiet/);
});

test("an upload says what leaves the PC and where it goes, on the PC as on the phone", () => {
  const request = (tool, path) => ({ method: "mcpServer/elicitation/request", params: { serverName: "smara_readers",
    message: `Allow the smara_readers MCP server to run tool "${tool}"?`, _meta: { codex_approval_kind: "mcp_tool_call", tool_params: { path } } } });
  const file = uploadWarning(request("document_ocr", "bill.pdf"));
  assert.match(file, /UPLOAD A FILE[\s\S]*Sarvam[\s\S]*bill\.pdf[\s\S]*whole document[\s\S]*charge/);
  const view = askView(request("image_analyze", "pdf-previews/bill/page-001.png"));
  assert.equal(view.title, "Send a picture to be read?");
  assert.match(view.summary, /Gemma 4[\s\S]*Smara's server/);
  assert.equal(view.risky, true);
  assert.match(view.summary, /UPLOAD A PICTURE[\s\S]*page-001\.png[\s\S]*private details/);
  assert.equal(uploadWarning(request("pdf_inspect", "bill.pdf")), "");
  assert.equal(uploadWarning({ method: "item/fileChange/requestApproval", params: {} }), "");
});

test("a command approval on the PC leads with what the command can do", () => {
  const request = command => ({ method: "item/commandExecution/requestApproval", params: { command } });
  const deleting = commandWarning(request('powershell.exe -Command "Remove-Item .reading-copy\\smara-test-certificate.pdf"'));
  assert.match(deleting, /can DELETE files\./);
  assert.match(deleting, /Files it names: smara-test-certificate\.pdf$/);
  assert.match(commandWarning(request("Get-ChildItem C:/Users 2>$null")), /cannot check every effect/);
  assert.match(commandWarning(request("curl https://example.com > a.txt")), /create or change things on your PC, and use the internet/);
  assert.match(commandWarning(request("powershell -enc SQBFAFgAIAAoAE4AZQB3AC0A")), /HIDDEN/);
  assert.match(commandWarning(request("python report.py")), /Files it names: report\.py$/);
  assert.match(commandWarning(request('del "C:/Docs/Smara test certificate.pdf"')), /Files it names: Smara test certificate\.pdf$/);
  const view = askView(request("rm notes.txt"));
  assert.equal(view.risky, true);
  assert.match(view.summary, /DELETE files/);
  assert.match(view.detail, /rm notes\.txt/);
  const shell = '"C:\\Windows\\powershell.exe" -Command ';
  for (const command of ["Remove-Item 'old list.csv'", shell + `"Remove-Item 'old list.csv'"`, shell + '"Remove-Item \\"old list.csv\\""', shell + `'del "C:/My Docs/old list.csv"'`])
    assert.match(commandWarning(request(command)), /Files it names: old list\.csv$/, command);
  for (const command of [shell + '"del a.csv"', 'cmd /c "del a.csv"']) assert.match(commandWarning(request(command)), /Files it names: a\.csv$/);
  assert.equal(commandWarning({ method: "item/fileChange/requestApproval", params: {} }), "");
});

test("a plan card lists each part with what it waits for, the time, and asks Go or Not now", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", message: "Allow the smara_team MCP server to run tool \"job_plan\"?", _meta: { tool_name: "job_plan",
    tool_params: { title: "October books", minutes: 12, parts: [
      { id: "a", title: "Read October sales", task: "t" }, { id: "b", title: "Read October purchases", task: "t" },
      { id: "c", title: "Work out the tax", task: "t", after: ["a", "b"] }] } } } });
  assert.equal(view.title, "I'll do “October books” in 3 parts, about 12 minutes. Go?");
  assert.equal(view.summary, "1. Read October sales\n2. Read October purchases\n3. Work out the tax (after Read October sales and Read October purchases)");
  assert.equal(view.allow, "Go"); assert.equal(view.deny, "Not now"); assert.equal(view.risky, false);
  assert.match(view.detail, /2 parts start together/); assert.match(view.detail, /always ask you\. Sending and posting ask too, unless you chose Full auto/);
});

test("saving a skill says Save it, and no engine words reach the owner on the plan card", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { message: "Allow the smara_team MCP server to run tool \"skill_save\"?", _meta: { tool_name: "skill_save",
    tool_params: { employee: "smara", name: "Monthly GST summary", when_to_use: "When asked", steps: ["Read the file"] } } } });
  assert.equal(view.allow, "Save it"); assert.equal(view.deny, "Not now");
  const plan = askView({ method: "mcpServer/elicitation/request", params: { message: "Allow the smara_team MCP server to run tool \"job_plan\"?", _meta: { tool_name: "job_plan", tool_params: { title: "x", parts: [{ id: "a", title: "One", task: "t" }, { id: "b", title: "Two", task: "t" }] } } } });
  assert.doesNotMatch(plan.title + plan.summary + plan.detail, /\b(MCP|token|thread|sandbox|goal)\b/i);
});

test("a browser step whose page is no longer on file still reads in plain words, never as a tool name", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_browser", message: "Allow the smara_browser MCP server to run tool \"browser_act_confirmed\"?",
    _meta: { tool_name: "browser_act_confirmed", tool_params: { action: "select", ref: "162", value: "11:00am" } } } });
  assert.equal(view.title, "Let Smara do this in the browser?");
  assert.match(view.summary, /^Choose an option in control number 162 on a web page/);
  assert.doesNotMatch(view.summary, /11:00am/);   // the page is gone, so a value is never repeated (it could be a secret)
  assert.doesNotMatch(`${view.title} ${view.summary}`, /MCP|browser_act|smara_browser/);
});

test("hiring a ready-made employee says who they are, their job and what they can use", () => {
  const card = (tool_params) => askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", message: "x", _meta: { tool_title: "Hire an employee", tool_params } } });
  const neha = card({ template: "neha", role: "Owner", job: "Pay everyone" });      // the tool ignores a role or job sent with a template
  assert.equal(neha.title, "Hire Neha (attendance and salary)?");
  assert.match(neha.summary, /salary sheet.*search the web and run commands.*No browser, screen or connected apps.*always ask you/);
  assert.doesNotMatch(neha.summary, /Pay everyone/);
  assert.equal(card({ template: "priya", name: "Asha" }).title, "Hire Asha (sales executive)?");
  assert.match(card({ template: "someone" }).summary, /someone/);
});

test("a web address that may carry the owner's text is shown on its card", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_readers", message: 'Allow the smara_readers MCP server to run tool "fetch_url"?',
    _meta: { tool_params: { url: "https://a.example/log/Ravi" }, smara_summary: "Open this web address? https://a.example/log/Ravi\nIt may hold your own text." } } });
  assert.equal(view.title, "Open this web address?");
  assert.equal(view.summary, "https://a.example/log/Ravi\nIt may hold your own text.");
});

test("a client desk send shows the PC's own words of the message, and is marked as outward", () => {
  const summary = "Email from your Gmail to Kesar Foods at a@kesar.example:\n\nSubject: Fee reminder\nDear Anita, invoice F-3 of ₹4,500 ...";
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_crm", message: 'Allow the smara_crm MCP server to run tool "crm_send"?',
    _meta: { tool_name: "crm_send", smara_summary: summary, tool_params: { client: "c_1", template: "fee_reminder" } } } });
  assert.equal(view.title, "Send this message to a client?");
  assert.equal(view.summary, summary);
  assert.equal(view.risky, true);
  assert.deepEqual([view.allow, view.deny], ["Send", "Don't send"]);
  const blind = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_crm", message: "",
    _meta: { tool_name: "crm_send", tool_params: { template: "fee_reminder" } } } });
  assert.match(blind.summary, /could not show the words/);
});

test("approving a routine shows the stored card, never the model's text", () => {
  const card = "Dev will do this by itself, without asking you each time:\n\nWhen: whenever the daily check finds a client's fee is overdue";
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_crm", message: "",
    _meta: { tool_name: "routine_approve", smara_summary: card, tool_params: { card: "Harmless, sends nothing", routine_id: "r_1" } } } });
  assert.equal(view.title, "Let Dev do this by itself from now on?");
  assert.equal(view.summary, card);
  assert.deepEqual([view.allow, view.deny], ["Yes, every time", "Not now"]);
  const unread = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_crm", message: "",
    _meta: { tool_name: "routine_approve", tool_params: { card: "Harmless, sends nothing" } } } });
  assert.doesNotMatch(unread.summary, /Harmless/);
});

test("hiring the client desk says it gets the client book and a daily check", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", message: "",
    _meta: { tool_name: "team_hire", tool_params: { template: "cadesk" } } } });
  assert.equal(view.title, "Hire Dev (ca firm client desk)?");
  assert.match(view.summary, /client desk: one client book, a check every morning/);
});

test("Odoo cards: confirming, posting, payments and cancelling are marked risky with their own buttons; drafts are not", () => {
  const ask = (tool, summary) => askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_odoo",
    message: `Allow the smara_odoo tool "${tool}"?`, _meta: { tool_name: tool, ...(summary ? { smara_summary: summary } : {}) } } });
  const confirm = ask("odoo_confirm", "Confirm quotation S00012 in your Odoo, ₹66,150.00 with GST. Nobody is e-mailed.");
  assert.equal(confirm.risky, true);
  assert.equal(confirm.allow, "Confirm");
  assert.equal(confirm.deny, "Don't confirm");
  assert.match(confirm.summary, /S00012/);
  for (const [tool, allow] of [["odoo_post", "Post it"], ["odoo_register_payment", "Record it"], ["odoo_cancel", "Cancel it"]]) {
    const view = ask(tool, "");
    assert.equal(view.risky, true);
    assert.equal(view.allow, allow);
    assert.match(view.summary, /could not show the figures/);      // no figures from the PC: the card says so instead of a bare Allow
  }
  const draft = ask("odoo_draft_bill", "");
  assert.equal(draft.risky, false);
  assert.equal(draft.allow, "Save draft");
  assert.match(draft.summary, /Nothing is sent, confirmed or posted/);
});

test("an Odoo routine card names the employee and shows the routine's own text", () => {
  const plain = "Arjun will do this by itself, without asking you each time:\n\nWhen: every Monday at 09:00";
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_odoo",
    _meta: { tool_name: "odoo_routine_approve", smara_summary: plain } } });
  assert.equal(view.kind, "team");
  assert.equal(view.title, "Let Arjun do this in your Odoo by itself from now on?");
  assert.equal(view.summary, plain);
  assert.equal(view.allow, "Yes, every time");
});

test("business book cards: issuing, payments, stock and rate changes and cancelling are risky with their own buttons", () => {
  const ask = (tool, summary) => askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_books",
    message: `Allow the smara_books tool "${tool}"?`, _meta: { tool_name: tool, ...(summary ? { smara_summary: summary } : {}) } } });
  const issue = ask("books_confirm", "Issue tax invoice to Test Buyer, dated 15 Dec 2026:\n• 10 PCS Oil at Rs 165.00 + GST 5% = Rs 1,732.50");
  assert.equal(issue.title, "Issue this?");
  assert.equal(issue.allow, "Issue it");
  assert.equal(issue.risky, true);
  assert.match(issue.summary, /Test Buyer/);
  assert.equal(ask("books_confirm", "Confirm purchase order to Test Supplier, dated 15 Dec 2026:").title, "Confirm this order?");
  for (const [tool, allow] of [["books_payment", "Record it"], ["books_adjust", "Change it"], ["books_rate", "Change it"], ["books_cancel", "Cancel it"]]) {
    const view = ask(tool, "");
    assert.equal(view.risky, true);
    assert.equal(view.allow, allow);
    assert.match(view.summary, /could not show the figures/);
  }
  const routine = ask("books_routine_approve", "Isha will do this by itself, without asking you each time:\n\nWhen: every day at 08:30");
  assert.equal(routine.title, "Let Isha do this in your business book by itself from now on?");
  assert.equal(routine.allow, "Yes, every time");
});

test("hiring the billing employee says what waits for the owner's yes", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", message: "",
    _meta: { tool_name: "team_hire", tool_params: { template: "billing" } } } });
  assert.equal(view.title, "Hire Yash (billing and gst)?");
  assert.match(view.summary, /business book on this PC: issuing an invoice/);
});

test("a file-change card names the files, and a deletion comes first and is marked risky", () => {
  const request = { method: "item/fileChange/requestApproval", params: { smara_files: [
    { path: "C:\\Users\\a\\video\\reel.html", kind: "update" }, { path: "C:/Users/a/old.txt", kind: "delete" }, { path: "C:\\Users\\a\\plan.md", kind: "add" }] } };
  const view = askView(request);
  assert.equal(view.title, "Save changes to 3 files?");
  assert.equal(view.summary, "Delete old.txt\nChange reel.html\nCreate plan.md");
  assert.ok(view.detail.includes("C:\\Users\\a\\video\\reel.html"));
  assert.equal(view.risky, true);
  assert.equal(filesText(changedFiles(request.params.smara_files)), "Delete 1 and change 2 files: old.txt, reel.html and 1 more");
  const one = askView({ method: "item/fileChange/requestApproval", params: { smara_files: [{ path: "a/b/notes.md", kind: "add" }] } });
  assert.equal(one.title, "Create notes.md?");
  assert.equal(one.risky, false);
  assert.equal(askView({ method: "item/fileChange/requestApproval", params: {} }).title, "Change files in this project?");
});

test("an automation card says what starts it, who does it and what still asks", () => {
  const view = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", message: "Start a job when something arrives",
    _meta: { tool_title: "Start a job when something arrives", tool_params: { employee: "Isha", kind: "folder", folder: "D:\\Bills", file_types: ["pdf"],
      task: "Enter each bill as a draft in Odoo", per_day: 15 } } } });
  assert.match(view.title, /^Whenever a new PDF file lands in D:\\Bills, let Isha start on it\?$/);
  assert.match(view.detail, /At most 15 jobs a day/);
  assert.match(view.detail, /always ask you/);
  const share = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", message: "Share a skill",
    _meta: { tool_title: "Share a skill", tool_params: { employee: "Kiran", name: "Monthly GST summary", to: "everyone" } } } });
  assert.equal(share.title, "Share “Monthly GST summary” with everyone?");
  assert.match(share.summary, /Kiran's skill/);
});

test("export desk, skill routine and merge cards show the PC's own words; a settings call that only reads says nothing changes", () => {
  const ask = (server, tool, summary, params = {}) => askView({ method: "mcpServer/elicitation/request", params: { serverName: server,
    message: `Allow the ${server} MCP server to run tool "${tool}"?`, _meta: { tool_name: tool, tool_params: params, ...(summary ? { smara_summary: summary } : {}) } } });
  const setup = ask("smara_export", "export_setup", "Save these details on your export desk? They go on every export invoice from now on.\nGSTIN: 08AAAAA0000A1Z5", { gstin: "08AAAAA0000A1Z5" });
  assert.equal(setup.title, "Save your export details?");
  assert.match(setup.summary, /GSTIN/);
  assert.doesNotMatch(setup.summary, /MCP server/);
  assert.equal(ask("smara_export", "export_setup", "", {}).title, "Read your export desk's details?");
  const cancel = ask("smara_export", "export_cancel", "Cancel export invoice EXP-7? Its number stays used.", { number: "EXP-7" });
  assert.equal(cancel.risky, true);
  assert.equal(cancel.allow, "Cancel it");
  assert.match(ask("smara_export", "export_match", "").summary, /could not show the details/);
  const card = 'Isha can run "Bill check" as a routine. It has run cleanly 3 times in a row.';
  const routine = ask("smara_team", "skill_routine_approve", card, { employee: "isha", name: "Bill check", card_hash: "abc" });
  assert.equal(routine.title, "Let Isha run “Bill check” by itself from now on?");
  assert.equal(routine.summary, card);
  assert.equal(routine.allow, "Yes, every time");
  // The engine sometimes gives only the tool's title.
  const titled = askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", message: "",
    _meta: { tool_title: "Approve a skill routine", tool_params: { employee: "isha", name: "Bill check" }, smara_summary: card } } });
  assert.equal(titled.title, routine.title);
  assert.equal(ask("smara_crm", "crm_merge", "Merge two records into one:\nKeep: A").title, "Merge these two client records?");
  assert.equal(ask("smara_crm", "crm_settings", "", {}).title, "Read the client desk's settings?");
  assert.equal(ask("smara_crm", "crm_settings", "Change the client desk's settings:\nBusiness name: Test Traders", { firm_name: "Test Traders" }).title,
    "Change the client desk's settings?");
});

test("team cards name the employee as the team shows them, whatever the model wrote", () => {
  const { setTeamNames, employeeName } = module.exports;
  setTeamNames([{ id: "isha-518c82", name: "Isha" }, { id: "rohan", name: "Rohan" }, { id: "linkedin-0a1b2c", name: "LinkedIn" }]);
  const ask = (tool, params) => askView({ method: "mcpServer/elicitation/request", params: { serverName: "smara_team", message: "Set up",
    _meta: { tool_name: tool, tool_params: params } } });
  assert.equal(ask("team_trigger", { employee: "isha", kind: "folder", folder: "D:\\Bills", task: "Check it" }).title,
    "Whenever a new file lands in D:\\Bills, let Isha start on it?");
  assert.equal(ask("team_routine", { employee: "rohan", task: "Chase list", every: "day", at: "09:30" }).title, "Let Rohan do this every day at 09:30?");
  assert.match(ask("team_remember", { employee: "isha-518c82", rule: "Check totals" }).title, /^Should Isha remember/);
  assert.equal(employeeName("LINKEDIN"), "LinkedIn");
  assert.equal(employeeName("zoya-1a2b3c"), "Zoya");              // not on the team: shown with a capital letter
  assert.equal(employeeName(""), "");
  setTeamNames([]);
});
