//! A picture the owner pasted, dropped or chose in the chat, saved into the open project so Smara can use the file too.
use base64::Engine as _;
use std::fs;
use std::io::{ErrorKind, Write};
use std::path::Path;

pub const FOLDER: &str = "Smara pictures";
const MAX_BYTES: usize = 8 * 1024 * 1024;

/// `picture` is a PNG or JPEG data URL. Returns the new file's path inside the project. Nothing is ever overwritten.
pub fn save(root: &Path, picture: &str) -> Result<String, String> {
    let (extension, magic, data) = if let Some(data) = picture.strip_prefix("data:image/png;base64,") {
        ("png", &b"\x89PNG\r\n\x1a\n"[..], data)
    } else if let Some(data) = picture.strip_prefix("data:image/jpeg;base64,") {
        ("jpg", &b"\xff\xd8\xff"[..], data)
    } else {
        return Err("Only PNG and JPEG pictures can be saved.".into());
    };
    if data.len() > MAX_BYTES / 3 * 4 + 4 { return Err("That picture is too large.".into()); }
    let bytes = base64::engine::general_purpose::STANDARD.decode(data).map_err(|_| "That picture is damaged.")?;
    if bytes.len() > MAX_BYTES || !bytes.starts_with(magic) { return Err("That picture is damaged or too large.".into()); }
    let root = fs::canonicalize(root).map_err(|_| "The selected project folder is unavailable.")?;
    let folder = root.join(FOLDER);
    match fs::create_dir(&folder) {
        Ok(()) => {}
        Err(error) if error.kind() == ErrorKind::AlreadyExists => {}
        Err(_) => return Err("Could not make a folder for pictures in this project.".into()),
    }
    // A link of this name must not carry the file out of the project.
    let folder = fs::canonicalize(folder).map_err(|_| "The pictures folder is unavailable.")?;
    if folder.parent() != Some(root.as_path()) || !folder.is_dir() { return Err("The pictures folder must be inside the project.".into()); }
    let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S");
    for number in 1..1000 {
        let name = if number == 1 { format!("picture-{stamp}.{extension}") } else { format!("picture-{stamp}-{number}.{extension}") };
        match fs::OpenOptions::new().write(true).create_new(true).open(folder.join(&name)) {
            Ok(mut file) => {
                file.write_all(&bytes).map_err(|_| "Could not save the picture.")?;
                return Ok(format!("{FOLDER}/{name}"));
            }
            Err(error) if error.kind() == ErrorKind::AlreadyExists => continue,
            Err(_) => return Err("Could not save the picture in this project.".into()),
        }
    }
    Err("Could not find a free name for the picture.".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn url(mime: &str, bytes: &[u8]) -> String {
        format!("data:{mime};base64,{}", base64::engine::general_purpose::STANDARD.encode(bytes))
    }

    #[test]
    fn pictures_are_saved_inside_the_project_and_never_overwritten() {
        let root = std::env::temp_dir().join(format!("smara-pictures-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        let picture = url("image/png", b"\x89PNG\r\n\x1a\nsynthetic");
        let first = save(&root, &picture).unwrap();
        let second = save(&root, &picture).unwrap();
        assert!(first.starts_with("Smara pictures/picture-") && first.ends_with(".png"));
        assert_ne!(first, second);
        assert_eq!(fs::read(root.join(&first)).unwrap(), b"\x89PNG\r\n\x1a\nsynthetic");
        assert!(save(&root, &url("image/jpeg", b"\xff\xd8\xffsynthetic")).unwrap().ends_with(".jpg"));
        assert!(save(&root, &url("image/png", b"MZ not a picture")).is_err());
        assert!(save(&root, &url("text/html", b"<p>")).is_err());
        assert!(save(&root, "data:image/png;base64,!!!").is_err());
        fs::remove_dir_all(&root).unwrap();
    }
}
