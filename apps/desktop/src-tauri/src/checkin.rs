//! Anonymous install count. Once a day the app tells Smara's server "this install is open": a random install id made on
//! this PC (not tied to the account, the PC name or any file), the app version and whether it came from the Microsoft
//! Store. Nothing else. The owner of the PC can turn it off in Settings → Help; the choice and the id live in
//! %APPDATA%\Smara\usage-count.json.
use serde_json::{json, Value};
use std::collections::hash_map::RandomState;
use std::hash::{BuildHasher, Hasher};
use std::path::PathBuf;

const URL: &str = "https://ai.syntarus.com/smara/desktop/checkin";
const LOOK_EVERY: std::time::Duration = std::time::Duration::from_secs(3 * 60 * 60);
const FIRST_LOOK: std::time::Duration = std::time::Duration::from_secs(20);

fn file() -> PathBuf { super::app_data_dir().join("usage-count.json") }

fn read() -> Value {
    std::fs::read_to_string(file()).ok().and_then(|text| serde_json::from_str(&text).ok()).unwrap_or_else(|| json!({}))
}

fn write(value: &Value) {
    let path = file();
    if let Some(dir) = path.parent() { let _ = std::fs::create_dir_all(dir); }
    let _ = std::fs::write(path, value.to_string());
}

/// 32 hex characters from the operating system's per-process random hash keys: no crate needed, never repeats in practice.
fn random_id() -> String {
    let part = || { let mut h = RandomState::new().build_hasher(); h.write_u128(std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0)); h.finish() };
    format!("{:016x}{:016x}", part(), part())
}

fn valid_id(id: &str) -> bool { id.len() == 32 && id.bytes().all(|b| b.is_ascii_hexdigit()) }

pub fn enabled() -> bool { read().get("off").and_then(Value::as_bool) != Some(true) }

pub fn set_enabled(on: bool) {
    let mut state = read();
    state["off"] = json!(!on);
    write(&state);
}

/// The install id, made the first time it is needed.
fn install_id() -> String {
    let mut state = read();
    if let Some(id) = state.get("install_id").and_then(Value::as_str).filter(|id| valid_id(id)) { return id.to_owned(); }
    let id = random_id();
    state["install_id"] = json!(id);
    write(&state);
    id
}

fn today() -> String { chrono::Local::now().format("%Y-%m-%d").to_string() }

async fn send_once() {
    if !enabled() || read().get("sent_day").and_then(Value::as_str) == Some(today().as_str()) { return; }
    let body = json!({"install_id": install_id(), "version": env!("CARGO_PKG_VERSION"),
                      "channel": if super::native_store_install() { "store" } else { "direct" }});
    let Ok(client) = reqwest::Client::builder().timeout(std::time::Duration::from_secs(15)).build() else { return };
    if let Ok(response) = client.post(URL).json(&body).send().await {
        if response.status().is_success() {
            let mut state = read();
            state["sent_day"] = json!(today());
            write(&state);
        }
    }
}

/// Runs for the life of the app: a first look shortly after start, then every few hours (it sends at most once a day).
pub fn start() {
    tauri::async_runtime::spawn(async {
        tokio::time::sleep(FIRST_LOOK).await;
        loop {
            send_once().await;
            tokio::time::sleep(LOOK_EVERY).await;
        }
    });
}

#[tauri::command]
pub fn native_usage_count() -> bool { enabled() }

#[tauri::command]
pub fn native_set_usage_count(on: bool) -> bool { set_enabled(on); enabled() }

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_are_32_hex_and_differ() {
        let (a, b) = (random_id(), random_id());
        assert!(valid_id(&a) && valid_id(&b));
        assert_ne!(a, b);
        assert!(!valid_id("not-an-id"));
    }
}
