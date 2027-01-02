//! The Browser pane's line to Smara's own browser: one short question to its helper on this PC (native_browser_live.py), one answer.
//! The port and token are read here from the browser's control file and never reach the page in the window.
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::path::Path;
use std::time::Duration;

const MAX_REPLY: u64 = 8 * 1024 * 1024;

fn ask(folder: &Path, id: &str, request: &Value) -> Result<Value, String> {
    if id.len() != 32 || !id.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) { return Err("Invalid browser session".into()); }
    let gone = || "Smara's browser is closed".to_owned();
    let text = std::fs::read_to_string(folder.join(format!("{id}.json"))).map_err(|_| gone())?;
    let control: Value = serde_json::from_str(&text).map_err(|_| gone())?;
    let port = control["live"]["port"].as_u64().and_then(|p| u16::try_from(p).ok()).filter(|p| *p > 0).ok_or_else(gone)?;
    let token = control["live"]["token"].as_str().ok_or_else(gone)?;
    let mut body = json!({"token": token, "do": request["do"]});
    for key in ["since", "events"] { if let Some(value) = request.get(key) { body[key] = value.clone(); } }
    let mut stream = TcpStream::connect_timeout(&SocketAddr::from((Ipv4Addr::LOCALHOST, port)), Duration::from_millis(800)).map_err(|_| gone())?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(12)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(3)));
    stream.write_all(format!("{body}\n").as_bytes()).map_err(|_| gone())?;
    let mut line = String::new();
    BufReader::new(stream.take(MAX_REPLY)).read_line(&mut line).map_err(|_| gone())?;
    let reply: Value = serde_json::from_str(&line).map_err(|_| gone())?;
    match reply["error"].as_str() { Some(error) => Err(error.to_owned()), None => Ok(reply) }
}

#[tauri::command]
pub async fn browser_live(id: String, request: Value) -> Result<Value, String> {
    if !matches!(request["do"].as_str(), Some("look" | "take" | "give_back" | "input")) { return Err("Unknown request".into()); }
    tauri::async_runtime::spawn_blocking(move || {
        let folder = crate::state_path().parent().map(|p| p.join("browser-sessions")).unwrap_or_default();
        ask(&folder, &id, &request)
    }).await.map_err(|_| "Browser pane failed".to_owned())?
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn asks_with_the_token_and_refuses_odd_ids() {
        let folder = std::env::temp_dir().join(format!("smara-live-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let listener = std::net::TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let id = "a".repeat(32);
        let port = listener.local_addr().unwrap().port();
        std::fs::write(folder.join(format!("{id}.json")), json!({"live": {"port": port, "token": "t"}}).to_string()).unwrap();
        let helper = std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            let mut line = String::new();
            BufReader::new(stream.try_clone().unwrap()).read_line(&mut line).unwrap();
            let mut stream = stream;
            stream.write_all(b"{\"seq\": 3}\n").unwrap();
            serde_json::from_str::<Value>(&line).unwrap()
        });
        assert_eq!(ask(&folder, &id, &json!({"do": "look", "since": 2})).unwrap()["seq"], 3);
        assert_eq!(helper.join().unwrap(), json!({"token": "t", "do": "look", "since": 2}));
        assert!(ask(&folder, "../desktop", &json!({"do": "look"})).is_err());
        assert!(ask(&folder, &"b".repeat(32), &json!({"do": "look"})).is_err());
        let _ = std::fs::remove_dir_all(folder);
    }
}
