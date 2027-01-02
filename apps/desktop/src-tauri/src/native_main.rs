//! Native-only Desktop shell. The Rust harness owns all agent/tool execution.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
use base64::Engine as _;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Mutex, OnceLock};
mod native_runtime;
mod browser_bridge;
mod browser_live;
mod control_bar;
mod checkin;
use native_runtime::{native_send, native_start, native_status, native_stop};

fn app_data_dir() -> PathBuf {
    std::env::var_os("SMARA_DESKTOP_DATA_DIR").map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(std::env::var_os("APPDATA").unwrap_or_default()).join("Smara"))
}
fn state_path() -> PathBuf {
    std::env::var_os("SMARA_DESKTOP_STATE").map(PathBuf::from).unwrap_or_else(|| app_data_dir().join("desktop.json"))
}
fn executor_executable() -> PathBuf {
    if let Some(path) = std::env::var_os("SMARA_DESKTOP_EXECUTABLE") { return PathBuf::from(path); }
    std::env::current_exe().unwrap_or_default().parent().unwrap_or(std::path::Path::new("."))
        .join("resources/smara-desktop.exe")
}
fn command_hidden(command: &mut Command) {
    #[cfg(windows)] {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
}
/// The background worker runs phone tasks (WhatsApp/Telegram -> this PC), routines and background jobs. Before 0.2.15 it
/// started only at Windows sign-in, so once it stopped (an update, a crash) phone tasks waited until the next sign-in.
/// Now the open app keeps one running: it starts the worker, and starts it again if it ends. A second worker exits at
/// once (the store is locked by the first, for example the one started at sign-in), so then the app only looks again
/// every few minutes. The worker keeps running after the app closes, as before.
fn keep_background_worker() {
    let Some(path) = std::env::current_exe().ok().and_then(|exe| exe.parent().map(|root| root.join("resources/smara-desktop.exe"))).filter(|path| path.is_file()) else {
        return; // a source checkout: no bundled worker
    };
    std::thread::spawn(move || {
        // The window comes first: the worker is a whole Python program (about a second of CPU), and starting it in the same
        // moment slowed the first screen. A few seconds' delay changes nothing for phone tasks.
        std::thread::sleep(std::time::Duration::from_secs(WORKER_START_DELAY_SECONDS));
        loop {
            let started = std::time::Instant::now();
            let mut command = Command::new(&path);
            command.arg("--native-goals").stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
            command_hidden(&mut command);
            if let Ok(mut child) = command.spawn() { let _ = child.wait(); }
            let pause = if started.elapsed() < std::time::Duration::from_secs(30) { 300 } else { 15 };
            std::thread::sleep(std::time::Duration::from_secs(pause));
        }
    });
}
const WORKER_START_DELAY_SECONDS: u64 = 8;
fn executor_command(args: &[String]) -> Command {
    let executable = executor_executable();
    let mut command = if executable.is_file() { Command::new(executable) } else {
        // Source fallback is development-only and targets the thin manager.
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let mut command = if cfg!(debug_assertions) {
            let mut command = Command::new(root.join(".venv/Scripts/python.exe"));
            command.args(["-m", "smara.native_management"]);
            command.env("PYTHONPATH", root.join("src"));
            command
        } else { Command::new(executable) };
        command_hidden(&mut command);
        command
    };
    command.args(args).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
    command.env("SMARA_DESKTOP_STATE", state_path());
    command.env("PYTHONIOENCODING", "utf-8").env("PYTHONUTF8", "1");
    command_hidden(&mut command);
    command
}
fn management(request: Value) -> Result<Value, String> {
    let mut process = executor_command(&["--native-manage".into()]).spawn().map_err(|_| "Native settings companion is unavailable")?;
    let mut input = process.stdin.take().ok_or("Settings stdin unavailable")?;
    if write!(input, "{request}").is_err() {
        let _ = process.kill(); let _ = process.wait();
        return Err("Cannot send native settings request".into());
    }
    drop(input);
    let output = process.stdout.take().ok_or("Settings output unavailable")?;
    let reader = std::thread::spawn(move || {
        let mut bytes = Vec::new();
        output.take(8_000_001).read_to_end(&mut bytes).map(|_| bytes)
    });
    let mut finished = false;
    let long = request["operation"] == "outreach" || (request["operation"] == "teach" && request["action"] == "draft");   // a model writes the draft
    let polls = if long { 4500 } else { 1500 };   // checked every 20 ms: the same 90 s / 30 s limits, without up to 100 ms of idle wait per call
    for _ in 0..polls {
        if process.try_wait().map_err(|_| "Cannot inspect settings companion")?.is_some() { finished = true; break; }
        std::thread::sleep(std::time::Duration::from_millis(20));
    }
    if !finished {
        let _ = process.kill(); let _ = process.wait();
        return Err("Settings request timed out; check saved state before retrying".into());
    }
    let bytes = reader.join().map_err(|_| "Cannot read settings response")?.map_err(|_| "Cannot read settings response")?;
    settings_reply(&bytes)
}
fn settings_reply(bytes: &[u8]) -> Result<Value, String> {
    if bytes.len() > 8_000_000 { return Err("Settings response exceeds safety limit".into()); }
    let reply: Value = serde_json::from_slice(bytes).map_err(|_| "Invalid settings response")?;
    if let Some(error) = reply.get("error").and_then(Value::as_str) { return Err(error.to_owned()); }
    reply.get("result").cloned().ok_or("Missing settings response".into())
}

/// Voice (the mic button, Read aloud and Talk) keeps one helper running instead of starting the packaged engine for every
/// clip: each start costs about half a second, and each new connection to the speech service another round trip, both
/// on the path between the owner stopping speaking and hearing the answer. The helper answers one request per line, in
/// order, and ends by itself after ten idle minutes or when this window closes its input. Hearing the owner has a helper
/// of its own: in Talk, what they say while Smara works must not wait behind a sentence that is still being made.
struct VoiceHelper { child: Child, input: ChildStdin, replies: std::sync::mpsc::Receiver<String>, used: std::time::Instant }
/// The helper leaves after ten idle minutes (native_voice.IDLE_SECONDS); one this close to that is replaced before a clip is
/// sent, so a clip never goes to a helper that is just leaving.
const VOICE_HELPER_FRESH: std::time::Duration = std::time::Duration::from_secs(540);
fn voice_slot(hearing: bool) -> &'static Mutex<Option<VoiceHelper>> {
    static SLOTS: OnceLock<[Mutex<Option<VoiceHelper>>; 2]> = OnceLock::new();
    &SLOTS.get_or_init(|| [Mutex::new(None), Mutex::new(None)])[usize::from(hearing)]
}
fn start_voice_helper() -> Option<VoiceHelper> {
    let mut child = executor_command(&["--native-voice".into()]).spawn().ok()?;
    let (Some(input), Some(output)) = (child.stdin.take(), child.stdout.take()) else { let _ = child.kill(); let _ = child.wait(); return None; };
    let (send, replies) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut lines = BufReader::new(output);
        loop {
            let mut line = String::new();
            match lines.read_line(&mut line) { Ok(0) | Err(_) => break, Ok(_) => if send.send(line).is_err() { break } }
        }
    });
    Some(VoiceHelper { child, input, replies, used: std::time::Instant::now() })
}
fn end_voice_helper(slot: &mut Option<VoiceHelper>) {
    if let Some(mut helper) = slot.take() { let _ = helper.child.kill(); let _ = helper.child.wait(); }
}
fn voice(request: Value) -> Result<Value, String> {
    let line = request.get("voice").cloned().unwrap_or(Value::Null).to_string();
    let action = request.pointer("/voice/action").and_then(Value::as_str).unwrap_or_default();
    // Talk asks for the status when it opens: the hearing helper starts then too, so the first thing said does not wait for it.
    if action == "status" {
        if let Ok(mut other) = voice_slot(true).try_lock() { if other.is_none() { *other = start_voice_helper(); } }
    }
    let mut slot = voice_slot(action == "transcribe").lock().map_err(|_| "Voice is unavailable")?;
    for _ in 0..2 {
        if slot.as_mut().is_some_and(|helper| !matches!(helper.child.try_wait(), Ok(None)) || helper.used.elapsed() > VOICE_HELPER_FRESH) { end_voice_helper(&mut slot); }
        if slot.is_none() { *slot = start_voice_helper(); }
        let Some(helper) = slot.as_mut() else { break };
        // A helper that had just ended takes no input: start a new one once. Nothing reached the speech service.
        if writeln!(helper.input, "{line}").and_then(|_| helper.input.flush()).is_err() { end_voice_helper(&mut slot); continue; }
        helper.used = std::time::Instant::now();
        // Sent but not answered: say so and do not send it again, so a clip is never charged twice.
        return match helper.replies.recv_timeout(std::time::Duration::from_secs(50)) {
            Ok(reply) => settings_reply(reply.trim_end().as_bytes()),
            Err(std::sync::mpsc::RecvTimeoutError::Timeout) => { end_voice_helper(&mut slot); Err("Voice did not answer in time. Nothing was retried; try again.".into()) }
            Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => { end_voice_helper(&mut slot); Err("Voice stopped unexpectedly. Nothing was retried; try again.".into()) }
        };
    }
    drop(slot);
    management(request)                       // the helper could not start: the one-off path still works
}
#[tauri::command]
async fn native_manage(request: Value) -> Result<Value, String> {
    if !request.get("operation").and_then(Value::as_str).is_some_and(|operation| UI_SETTINGS_OPERATIONS.contains(&operation)) {
        return Err("Unsupported UI settings operation; secret reads and legacy execution are unavailable".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        let operation = request["operation"].as_str().unwrap_or_default().to_owned();
        // Only changes to what the running runtime was started with stop it. Everything else (memory, search,
        // other models' keys, probes, outreach, adding a project) runs while the chat stays connected.
        let running = native_runtime::running_profile();
        let restart = native_runtime::needs_runtime_restart(&operation, &request,
            running.as_ref().map(|(profile, key)| (profile.as_str(), key.as_str())));
        let outcome = if operation == "voice" { voice(request) }
            else if restart { native_runtime::with_disconnected(|| management(request)) } else { management(request) };
        if outcome.is_ok() && refreshes_snapshot(&operation) {
            invalidate_snapshot();
            refresh_snapshot();
        }
        outcome
    }).await.map_err(|_| "Settings worker failed".to_owned())?
}
/// Local, user-directed Git operations, not a model tool or shell escape.
#[tauri::command]
async fn native_review(request: Value) -> Result<Value, String> {
    let operation = request.get("operation").and_then(Value::as_str).unwrap_or_default();
    if !matches!(operation, "status" | "file" | "capture" | "seal" | "apply" | "recover") {
        return Err("Unsupported Git review operation".into());
    }
    let read_only = matches!(operation, "status" | "file");
    tauri::async_runtime::spawn_blocking(move || {
        let action = || management(json!({"operation": "review", "review": request}));
        if read_only { action() } else { native_runtime::with_review_idle(action) }
    }).await.map_err(|_| "Git review worker failed".to_owned())?
}
#[derive(Clone)]
struct Connection { allowed_roots: Vec<String>, active_workspace: String }

/// Projects and model profiles, read once from the executor and kept in memory. Every terminal, send and
/// model start used to launch a new executor process for this; now they read this snapshot.
#[derive(Clone)]
struct Snapshot { connection: Connection, profiles: Result<Vec<LocalModelProfile>, String> }

/// Bumped on every invalidation, so a load that started before a project or model change cannot store stale data.
static SNAPSHOT_EPOCH: AtomicU64 = AtomicU64::new(0);
/// At most one background load at a time.
static SNAPSHOT_LOADING: AtomicBool = AtomicBool::new(false);

fn snapshot_slot() -> &'static Mutex<Option<Snapshot>> {
    static SLOT: OnceLock<Mutex<Option<Snapshot>>> = OnceLock::new();
    SLOT.get_or_init(|| Mutex::new(None))
}

/// True from the moment the app starts until the first settings read finishes. While it is true, the window's own first
/// settings request waits for that read instead of starting a second one (each read is a whole Python program).
static LAUNCH_PENDING: AtomicBool = AtomicBool::new(false);
fn launch_slot() -> &'static Mutex<Option<Value>> {
    static SLOT: OnceLock<Mutex<Option<Value>>> = OnceLock::new();
    SLOT.get_or_init(|| Mutex::new(None))
}
fn hand_out_once(slot: &Mutex<Option<Value>>) -> Option<Value> { slot.lock().ok().and_then(|mut value| value.take()) }
fn take_launch_settings() -> Option<Value> { hand_out_once(launch_slot()) }

/// Starts reading settings at once, before the window has loaded its page, so the page finds them ready.
fn preload_settings() {
    LAUNCH_PENDING.store(true, Ordering::SeqCst);
    refresh_snapshot();
}

/// The window's first settings request: the read started at launch (without a second program start), or a fresh read
/// if there is none (a failed first read, a settings change since, or a page reload).
#[tauri::command]
async fn native_startup_settings() -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(|| {
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(60);
        loop {
            if let Some(value) = take_launch_settings() { return Ok(value); }
            if !LAUNCH_PENDING.load(Ordering::SeqCst) || std::time::Instant::now() > deadline { break; }
            std::thread::sleep(std::time::Duration::from_millis(10));
        }
        if let Some(value) = take_launch_settings() { return Ok(value); }
        management(json!({"operation": "bootstrap"}))
    }).await.map_err(|_| "Settings worker failed".to_owned())?
}

fn load_snapshot() -> Result<Snapshot, String> {
    let epoch = SNAPSHOT_EPOCH.load(Ordering::SeqCst);
    let value = management(json!({"operation":"bootstrap"}))?;
    let preferences = value.get("preferences").ok_or("Project settings are unavailable")?;
    let connection = Connection {
        allowed_roots: preferences["projects"].as_array().ok_or("Projects are invalid")?
            .iter().filter_map(|p| p["workspace"].as_str().map(str::to_owned)).collect(),
        active_workspace: preferences["workspace"].as_str().ok_or("Choose a project first")?.to_owned(),
    };
    let profiles: Result<Vec<LocalModelProfile>, String> = serde_json::from_value(value["profiles"].clone())
        .map_err(|_| "Invalid native model profiles".to_owned());
    let snapshot = Snapshot { connection, profiles };
    if SNAPSHOT_EPOCH.load(Ordering::SeqCst) == epoch {
        if let Ok(mut slot) = snapshot_slot().lock() { *slot = Some(snapshot.clone()); }
        if LAUNCH_PENDING.load(Ordering::SeqCst) {
            if let Ok(mut slot) = launch_slot().lock() { *slot = Some(value); }
        }
    }
    Ok(snapshot)
}

/// Loads the snapshot if nothing is cached. Only worker threads and startup may call this, because a cold load
/// starts the executor and waits for it.
fn cached_snapshot() -> Result<Snapshot, String> {
    if let Some(snapshot) = snapshot_slot().lock().map_err(|_| "Settings cache is unavailable")?.clone() { return Ok(snapshot); }
    load_snapshot()
}

/// For the send path: in memory only. With nothing cached, it starts a background load and asks the caller to retry.
fn cached_snapshot_or_refresh() -> Result<Snapshot, String> {
    if let Some(snapshot) = snapshot_slot().lock().map_err(|_| "Settings cache is unavailable")?.clone() { return Ok(snapshot); }
    refresh_snapshot();
    Err("Project settings are still loading. Try the terminal again in a moment.".into())
}

fn refresh_snapshot() {
    if SNAPSHOT_LOADING.swap(true, Ordering::SeqCst) { return; }
    std::thread::spawn(|| {
        // A settings change during a load makes that load discard its result. Load again, a few times at most,
        // so the cache is not left empty until the next terminal send.
        let mut epoch = SNAPSHOT_EPOCH.load(Ordering::SeqCst);
        for _ in 0..3 {
            let _ = load_snapshot();
            if SNAPSHOT_EPOCH.load(Ordering::SeqCst) == epoch { break; }
            epoch = SNAPSHOT_EPOCH.load(Ordering::SeqCst);
        }
        LAUNCH_PENDING.store(false, Ordering::SeqCst);
        SNAPSHOT_LOADING.store(false, Ordering::SeqCst);
        // An invalidation that landed after the last check was refused while the flag was set: queue one more load.
        if SNAPSHOT_EPOCH.load(Ordering::SeqCst) != epoch { refresh_snapshot(); }
    });
}

fn invalidate_snapshot() {
    SNAPSHOT_EPOCH.fetch_add(1, Ordering::SeqCst);
    if let Ok(mut slot) = snapshot_slot().lock() { *slot = None; }
    let _ = take_launch_settings();   // a settings change makes the read made at launch stale
}

/// Settings operations the UI may request. Anything else (secret reads, legacy execution) is refused here.
const UI_SETTINGS_OPERATIONS: &[&str] = &["bootstrap", "runtime_health", "goals", "background", "browser_control", "computer_control",
    "voice", "outreach", "save_outreach", "add_project", "select_project", "save_project_options", "select_model", "select_search",
    "save_credential", "delete_credential", "save_model", "save_memory", "test_memory", "test_model", "test_search", "agents", "hire", "audit", "hosted_approvals", "hosted_memory", "hosted_login", "connectors", "teach", "triggers", "save_site_login", "delete_site_login", "client_desk"];

/// Operations after which the cached projects or model profiles are stale. Settings that do not affect
/// them (memory, search, keys for other models, probes, outreach) leave the cache alone.
pub fn refreshes_snapshot(operation: &str) -> bool {
    matches!(operation, "add_project" | "select_project" | "save_project_options" | "select_model" | "save_model")
}

fn current_connection() -> Result<Connection, String> {
    Ok(cached_snapshot()?.connection)
}
fn selected_workspace_dir(workspace: &str, roots: &[String]) -> Result<Option<PathBuf>, String> {
    let path = PathBuf::from(workspace);
    if !path.is_absolute() { return Err("Choose an absolute project folder".into()); }
    let canonical = std::fs::canonicalize(path).map_err(|_| "Project folder is unavailable")?;
    if !canonical.is_dir() || !roots.iter().filter_map(|r| std::fs::canonicalize(r).ok()).any(|r| r == canonical) {
        return Err("Add this exact folder as a project first; another project's access does not apply".into());
    }
    Ok(Some(canonical))
}

const MAX_INLINE_TEXT_PREVIEW_BYTES: u64 = 1_000_000;
const MAX_INLINE_BINARY_PREVIEW_BYTES: u64 = 8 * 1024 * 1024;

#[derive(Debug, Clone, Serialize)]
struct NativeFilePreview {
    file_name: String,
    relative_path: String,
    size_bytes: u64,
    extension: String,
    kind: String,
    content: Option<String>,
    data_url: Option<String>,
    note: Option<String>,
    can_open_externally: bool,
}

fn can_open_workspace_file_externally(extension: &str) -> bool {
    matches!(extension,
        "txt" | "md" | "markdown" | "pdf" | "png" | "jpg" | "jpeg" | "gif" | "webp"
        | "docx" | "xlsx" | "pptx" | "odt" | "ods" | "odp"
    )
}

fn active_preview_workspace(workspace: &str) -> Result<PathBuf, String> {
    let connection = current_connection()?;
    let active = selected_workspace_dir(&connection.active_workspace, &connection.allowed_roots)?
        .ok_or_else(|| "Choose a project before previewing files.".to_owned())?;
    let requested = selected_workspace_dir(workspace, &connection.allowed_roots)?
        .ok_or_else(|| "Choose a project before previewing files.".to_owned())?;
    if active != requested { return Err("Preview is limited to the currently selected project.".to_owned()); }
    Ok(active)
}

fn canonical_workspace_file(root: &Path, requested: &str) -> Result<(PathBuf, PathBuf), String> {
    if requested.trim().is_empty() { return Err("Choose a file to preview.".to_owned()); }
    let root = fs::canonicalize(root).map_err(|_| "The selected project folder is unavailable.".to_owned())?;
    let input = PathBuf::from(requested);
    let candidate = if input.is_absolute() { input } else { root.join(input) };
    let path = fs::canonicalize(candidate).map_err(|_| "The file is missing or inaccessible.".to_owned())?;
    if !path.starts_with(&root) { return Err("Preview is limited to files inside the selected project.".to_owned()); }
    if !fs::metadata(&path).map_err(|_| "The file is missing or inaccessible.".to_owned())?.is_file() {
        return Err("Only regular files can be previewed.".to_owned());
    }
    Ok((root, path))
}

fn read_preview_bytes(path: &Path, limit: u64) -> Result<Option<Vec<u8>>, String> {
    let mut bytes = Vec::new();
    fs::File::open(path).map_err(|_| "The file could not be read.".to_owned())?
        .take(limit + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| "The file could not be read.".to_owned())?;
    if bytes.len() as u64 > limit { Ok(None) } else { Ok(Some(bytes)) }
}

fn workspace_file_preview(root: &Path, requested: &str) -> Result<NativeFilePreview, String> {
    let (root, path) = canonical_workspace_file(root, requested)?;
    let size_bytes = fs::metadata(&path).map_err(|_| "The file is missing or inaccessible.".to_owned())?.len();
    let extension = path.extension().and_then(|value| value.to_str()).unwrap_or("").to_ascii_lowercase();
    let can_open_externally = can_open_workspace_file_externally(&extension);
    let file_name = path.file_name().and_then(|value| value.to_str()).unwrap_or("File").to_owned();
    let relative_path = path.strip_prefix(&root).map_err(|_| "Preview is limited to files inside the selected project.".to_owned())?
        .to_string_lossy().replace('\\', "/");
    let text_extensions = ["txt", "md", "markdown", "csv", "tsv", "json", "jsonl", "yaml", "yml", "toml", "xml", "html", "htm", "css", "js", "jsx", "ts", "tsx", "mjs", "cjs", "py", "rs", "go", "java", "c", "h", "cpp", "hpp", "sh", "bash", "ps1", "bat", "sql", "log", "ini"];
    if text_extensions.contains(&extension.as_str()) {
        if size_bytes > MAX_INLINE_TEXT_PREVIEW_BYTES {
            return Ok(NativeFilePreview { file_name, relative_path, size_bytes, extension, kind: "too_large".to_owned(), content: None, data_url: None, note: Some("Text previews are limited to 1 MB.".to_owned()), can_open_externally });
        }
        let Some(bytes) = read_preview_bytes(&path, MAX_INLINE_TEXT_PREVIEW_BYTES)? else {
            return Ok(NativeFilePreview { file_name, relative_path, size_bytes, extension, kind: "too_large".to_owned(), content: None, data_url: None, note: Some("Text previews are limited to 1 MB.".to_owned()), can_open_externally });
        };
        return match String::from_utf8(bytes) {
            Ok(content) => Ok(NativeFilePreview { file_name, relative_path, size_bytes, extension, kind: "text".to_owned(), content: Some(content), data_url: None, note: None, can_open_externally }),
            Err(_) => Ok(NativeFilePreview { file_name, relative_path, size_bytes, extension, kind: "unsupported".to_owned(), content: None, data_url: None, note: Some("This file is not UTF-8 text and cannot be shown inline.".to_owned()), can_open_externally }),
        };
    }
    let (kind, mime) = match extension.as_str() {
        "pdf" => ("pdf", "application/pdf"),
        "png" => ("image", "image/png"),
        "jpg" | "jpeg" => ("image", "image/jpeg"),
        "gif" => ("image", "image/gif"),
        "webp" => ("image", "image/webp"),
        _ => return Ok(NativeFilePreview { file_name, relative_path, size_bytes, extension, kind: "unsupported".to_owned(), content: None, data_url: None, note: Some(if can_open_externally { "This format can be opened with its default viewer." } else { "This file type is not opened externally for safety." }.to_owned()), can_open_externally }),
    };
    if size_bytes > MAX_INLINE_BINARY_PREVIEW_BYTES {
        return Ok(NativeFilePreview { file_name, relative_path, size_bytes, extension, kind: "too_large".to_owned(), content: None, data_url: None, note: Some("PDF and image previews are limited to 8 MB.".to_owned()), can_open_externally });
    }
    let Some(bytes) = read_preview_bytes(&path, MAX_INLINE_BINARY_PREVIEW_BYTES)? else {
        return Ok(NativeFilePreview { file_name, relative_path, size_bytes, extension, kind: "too_large".to_owned(), content: None, data_url: None, note: Some("PDF and image previews are limited to 8 MB.".to_owned()), can_open_externally });
    };
    let encoded = base64::engine::general_purpose::STANDARD.encode(bytes);
    Ok(NativeFilePreview { file_name, relative_path, size_bytes, extension, kind: kind.to_owned(), content: None, data_url: Some(format!("data:{mime};base64,{encoded}")), note: None, can_open_externally })
}

#[tauri::command]
async fn native_preview_file(workspace: String, path: String) -> Result<NativeFilePreview, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let root = active_preview_workspace(&workspace)?;
        workspace_file_preview(&root, &path)
    }).await.map_err(|_| "File preview worker failed".to_owned())?
}

mod native_context;
mod native_pictures;

#[tauri::command]
async fn native_save_picture(workspace: String, picture: String) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        native_pictures::save(&active_preview_workspace(&workspace)?, &picture)
    }).await.map_err(|_| "Saving the picture failed".to_owned())?
}

#[tauri::command]
async fn native_project_files(workspace: String, path: String) -> Result<native_context::Listing, String> {
    tauri::async_runtime::spawn_blocking(move || {
        native_context::list(&active_preview_workspace(&workspace)?, &path)
    }).await.map_err(|_| "Project file listing failed".to_owned())?
}

#[tauri::command]
async fn native_open_workspace_file(workspace: String, path: String) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let root = active_preview_workspace(&workspace)?;
        let (_, resolved) = canonical_workspace_file(&root, &path)?;
        let extension = resolved.extension().and_then(|value| value.to_str()).unwrap_or("").to_ascii_lowercase();
        if !can_open_workspace_file_externally(&extension) {
            return Err("This file type is not opened externally for safety.".to_owned());
        }
        open::that_detached(&resolved).map_err(|_| "Could not open the file in its default app.".to_owned())
    }).await.map_err(|_| "File opener worker failed".to_owned())?
}
#[derive(Clone, Deserialize)]
struct LocalModelProfile { id: String, model: String, base_url: String, credential_name: String, auth_header: String, context_window: Option<u64> }
fn stored_local_model_profiles() -> Result<Vec<LocalModelProfile>, String> {
    cached_snapshot()?.profiles
}
fn resolve_local_secret(name: &str) -> Result<String, String> {
    let value = management(json!({"operation":"resolve_credential","name":name}))?;
    let secret = value["secret"].as_str().unwrap_or_default();
    if secret.is_empty() { return Err("Model credential is missing or unreadable. Update it in Settings → Models".into()); }
    Ok(secret.to_owned())
}
/// True when this copy was installed from the Microsoft Store (a packaged app lives under ...\WindowsApps\). The Store updates
/// those copies itself, so the app's own updater stays quiet.
#[tauri::command]
fn native_store_install() -> bool {
    std::env::current_exe().map(|path| path.to_string_lossy().to_ascii_lowercase().contains("\\windowsapps\\")).unwrap_or(false)
}
#[tauri::command]
fn native_open_url(url: String) -> Result<(), String> {
    let parsed = reqwest::Url::parse(&url).map_err(|_| "Invalid link")?;
    if !matches!(parsed.scheme(), "http" | "https") || parsed.host_str().is_none() || !parsed.username().is_empty() || parsed.password().is_some() {
        return Err("Only HTTP(S) links without credentials can be opened".into());
    }
    open::that_detached(parsed.as_str()).map_err(|_| "Cannot open link".into())
}
fn main() {
    if std::env::args().nth(1).as_deref() == Some("--browser-bridge") {
        // The PC browser helper's startup entry and self-repair task launch this window-less app; it runs the bundled
        // helper hidden (no console, no Python needed). Every argument after the flag is passed on unchanged.
        if let Some(path) = browser_bridge::bundled_helper() {
            let mut command = Command::new(path);
            command.args(std::env::args_os().skip(1)).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
            command_hidden(&mut command);
            let _ = command.spawn();
        }
        return;
    }
    if std::env::args().any(|argument| argument == "--background-worker") {
        // The GUI-subsystem executable is the login launcher. Its frozen
        // JSON-RPC companion retains console stdio but is launched hidden.
        // Never render a chat window, grant permissions, or enable a schedule.
        let companion = std::env::current_exe().ok().and_then(|path| path.parent().map(|root| root.join("resources/smara-desktop.exe")));
        if let Some(path) = companion.filter(|path| path.is_file()) {
            let mut command = Command::new(path);
            command.arg("--native-goals").stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
            command_hidden(&mut command);
            let _ = command.spawn(); // The worker's ledger reports startup/health.
        }
        return;
    }
    // Load projects and model profiles in the background, as the very first thing: the window's page and the first terminal
    // command find them ready. (This used to wait for the window to be built, about a second later.)
    preload_settings();
    tauri::Builder::default()
        // Updates come from Smara's server and install only if signed with Smara's update key (public key in tauri.conf).
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .invoke_handler(tauri::generate_handler![native_status, native_start, native_send, native_stop, native_manage, native_startup_settings, native_review, native_open_url, native_store_install, checkin::native_usage_count, checkin::native_set_usage_count, native_preview_file, native_open_workspace_file, native_project_files, native_save_picture, browser_bridge::bridge_state, browser_bridge::bridge_check, browser_bridge::bridge_ensure, browser_bridge::bridge_stop, browser_bridge::bridge_pause, browser_bridge::bridge_pair, browser_bridge::bridge_unpair, browser_bridge::bridge_install_components, control_bar::computer_bar_state, control_bar::computer_bar_pause, control_bar::computer_bar_stop, browser_live::browser_live])
        .setup(|app| {
            browser_bridge::ensure_on_startup();
            checkin::start();
            keep_background_worker();
            // The on-screen "Smara is controlling your PC" bar and the Ctrl+Alt+Esc stop key.
            control_bar::start(app.handle().clone(), state_path().parent().map(Path::to_path_buf).unwrap_or_else(app_data_dir));
            Ok(())
        })
        .build(tauri::generate_context!()).expect("Could not build Smara")
        .run(|_, event| {
            if matches!(event, tauri::RunEvent::ExitRequested { .. }) { let _ = native_runtime::stop_current(); }
        });
}

#[cfg(test)]
mod artifact_preview_tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    struct TempWorkspace(PathBuf);

    impl TempWorkspace {
        fn new() -> Self {
            let nonce = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
            let base = std::env::temp_dir().join(format!("smara-preview-{}-{nonce}", std::process::id()));
            fs::create_dir_all(base.join("project")).unwrap();
            Self(base)
        }

        fn root(&self) -> PathBuf { self.0.join("project") }
    }

    impl Drop for TempWorkspace {
        fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); }
    }

    #[test]
    fn previews_utf8_text_and_reports_project_relative_path() {
        let temp = TempWorkspace::new();
        fs::create_dir_all(temp.root().join("reports")).unwrap();
        fs::write(temp.root().join("reports/summary.md"), "Verified summary").unwrap();

        let preview = workspace_file_preview(&temp.root(), "reports/summary.md").unwrap();

        assert_eq!(preview.kind, "text");
        assert_eq!(preview.relative_path, "reports/summary.md");
        assert_eq!(preview.content.as_deref(), Some("Verified summary"));
        assert!(preview.data_url.is_none());
    }

    #[test]
    fn refuses_paths_outside_the_selected_project() {
        let temp = TempWorkspace::new();
        fs::write(temp.0.join("outside.txt"), "private").unwrap();

        assert!(workspace_file_preview(&temp.root(), "../outside.txt").is_err());
        assert!(workspace_file_preview(&temp.root(), temp.0.join("outside.txt").to_str().unwrap()).is_err());
    }

    #[test]
    fn enforces_preview_size_caps_and_encodes_supported_images() {
        let temp = TempWorkspace::new();
        fs::write(temp.root().join("large.txt"), vec![b'x'; MAX_INLINE_TEXT_PREVIEW_BYTES as usize + 1]).unwrap();
        fs::write(temp.root().join("pixel.png"), [137, 80, 78, 71]).unwrap();

        let large = workspace_file_preview(&temp.root(), "large.txt").unwrap();
        assert_eq!(large.kind, "too_large");
        assert!(large.content.is_none());

        let image = workspace_file_preview(&temp.root(), "pixel.png").unwrap();
        assert_eq!(image.kind, "image");
        assert_eq!(image.data_url.as_deref(), Some("data:image/png;base64,iVBORw=="));
        assert!(image.can_open_externally);
    }

    #[test]
    fn external_open_is_allowlisted_and_never_launches_scripts_or_binaries() {
        assert!(can_open_workspace_file_externally("pdf"));
        assert!(can_open_workspace_file_externally("docx"));
        for extension in ["exe", "com", "bat", "cmd", "ps1", "vbs", "js", "html", "svg", "msi", "lnk"] {
            assert!(!can_open_workspace_file_externally(extension), "unexpected external open for {extension}");
        }
    }
}

#[cfg(test)]
mod snapshot_tests {
    use super::*;

    #[test]
    fn only_project_and_model_changes_refresh_the_cached_connection() {
        for op in ["add_project", "select_project", "save_project_options", "select_model", "save_model"] {
            assert!(refreshes_snapshot(op), "{op} must refresh the cache");
        }
        for op in ["save_memory", "select_search", "save_credential", "delete_credential", "test_model", "test_search",
            "save_outreach", "browser_control", "computer_control", "voice", "goals", "background", "bootstrap"] {
            assert!(!refreshes_snapshot(op), "{op} must leave the cache alone");
        }
    }

    #[test]
    fn agent_roster_is_a_ui_operation_that_never_restarts_the_runtime() {
        assert!(UI_SETTINGS_OPERATIONS.contains(&"agents"));
        assert!(UI_SETTINGS_OPERATIONS.contains(&"hire"));
        assert!(!native_runtime::needs_runtime_restart("hire", &json!({"action": "hire"}), Some(("local:glm", "GLM_KEY"))));
        assert!(UI_SETTINGS_OPERATIONS.contains(&"hosted_login"));
        assert!(UI_SETTINGS_OPERATIONS.contains(&"teach"));
        assert!(UI_SETTINGS_OPERATIONS.contains(&"connectors"));
        assert!(UI_SETTINGS_OPERATIONS.contains(&"client_desk"));
        assert!(!native_runtime::needs_runtime_restart("client_desk", &json!({"action": "pause"}), Some(("local:glm", "GLM_KEY"))));
        assert!(!refreshes_snapshot("agents"));
        assert!(!native_runtime::needs_runtime_restart("agents", &json!({"action": "assign"}), Some(("local:glm", "GLM_KEY"))));
        assert!(!UI_SETTINGS_OPERATIONS.contains(&"read_secret"));
    }

    #[test]
    fn the_settings_read_at_launch_is_handed_to_the_window_once() {
        let slot = Mutex::new(Some(json!({"preferences": {}})));
        assert!(hand_out_once(&slot).is_some(), "the window's first request gets the read made at launch");
        assert!(hand_out_once(&slot).is_none(), "a second request must read fresh settings, not the launch copy");
    }

    #[test]
    fn invalidation_bumps_the_epoch_so_an_in_flight_load_cannot_store_stale_data() {
        let before = SNAPSHOT_EPOCH.load(Ordering::SeqCst);
        invalidate_snapshot();
        assert_eq!(SNAPSHOT_EPOCH.load(Ordering::SeqCst), before + 1);
        assert!(snapshot_slot().lock().unwrap().is_none());
    }
}
