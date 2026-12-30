//! Keep the owner's files as they are while a sandboxed command runs.
//!
//! The sandbox lets a command write anywhere in the project folder, so it could
//! write over a file the owner put there. While the command runs, this launcher
//! holds each such file open and shares it for reading only. Windows then refuses
//! every write, delete, rename or replacement of it, by any route, and lets go by
//! itself when the launcher ends. Nothing about the file is changed.
//!
//! A file Smara made is not held. `made.jsonl` in the record folder, which
//! commands cannot write, lists each one with its size and time of change, so a
//! file the owner has changed since is theirs again.

use std::collections::HashMap;
use std::fs::File;
use std::fs::OpenOptions;
use std::io::Write;
use std::os::windows::fs::MetadataExt;
use std::os::windows::fs::OpenOptionsExt;
use std::path::Path;
use std::path::PathBuf;

use serde::Deserialize;
use serde::Serialize;
use windows_sys::Win32::Storage::FileSystem::DELETE;
use windows_sys::Win32::Storage::FileSystem::FILE_FLAG_DELETE_ON_CLOSE;
use windows_sys::Win32::Storage::FileSystem::FILE_FLAG_OPEN_NO_RECALL;
use windows_sys::Win32::Storage::FileSystem::FILE_GENERIC_WRITE;
use windows_sys::Win32::Storage::FileSystem::FILE_READ_DATA;
use windows_sys::Win32::Storage::FileSystem::FILE_SHARE_DELETE;
use windows_sys::Win32::Storage::FileSystem::FILE_SHARE_READ;
use windows_sys::Win32::Storage::FileSystem::FILE_SHARE_WRITE;

/// What an owner keeps in a code project as well as anywhere else.
const OFFICE: &[&str] = &[
    "xlsx", "xlsm", "xlsb", "xls", "ods", "csv", "tsv", "docx", "docm", "doc", "odt", "rtf", "pdf",
    "pptx", "ppt",
];
/// Files a program also writes for itself, so these are held outside code projects only.
const OTHER: &[&str] = &[
    "txt", "md", "jpg", "jpeg", "png", "gif", "bmp", "webp", "tif", "tiff", "heic", "svg", "psd",
    "mp3", "wav", "m4a", "ogg", "opus", "mp4", "mov", "mkv", "avi", "zip", "rar", "7z", "eml",
    "msg", "vcf",
];
const SKIP_FOLDERS: &[&str] = &[
    "node_modules",
    "appdata",
    "__pycache__",
    "venv",
    "site-packages",
    "program files",
    "windows",
];
/// Skipped in a code project only: "Target" is also where a shop keeps its sales targets.
const BUILT_FOLDERS: &[&str] = &["target", "dist", "build", "vendor"];
const CODE_FILES: &[&str] = &[
    "package.json",
    "cargo.toml",
    "pyproject.toml",
    "setup.py",
    "makefile",
    ".git",
];
const MAX_LOOKED_AT: usize = 200_000;
const THREADS: usize = 8;
const UNIX_EPOCH_TICKS: u64 = 116_444_736_000_000_000;

pub(super) const NOTE: &str = "Smara: files that were already in this folder can be read but not changed by a command. Save the new version under a new name, then put it in place with file_replace, which asks the owner. Deleting one with a delete command asks too.";

#[derive(Serialize, Deserialize)]
struct Made {
    path: String,
    size: u64,
    changed: u64,
}

struct Found {
    path: PathBuf,
    size: u64,
    changed: u64,
    created: u64,
}

pub(super) struct Originals {
    record: PathBuf,
    roots: Vec<PathBuf>,
    held: HashMap<String, Option<File>>,
    _running: Option<File>,
}

fn key(path: &Path) -> String {
    path.to_string_lossy()
        .trim_start_matches(r"\\?\")
        .to_lowercase()
}

fn ticks_since_epoch(ticks: u64) -> u64 {
    ticks.saturating_sub(UNIX_EPOCH_TICKS)
}

/// One folder's documents and the folders in it, and how many entries it has.
fn look_in(folder: &Path, inside_code: bool) -> (Vec<Found>, Vec<(PathBuf, bool)>, usize) {
    let (mut found, mut below) = (Vec::new(), Vec::new());
    let Ok(entries) = std::fs::read_dir(folder) else {
        return (found, below, 0);
    };
    let entries = entries
        .flatten()
        .map(|entry| (entry.file_name().to_string_lossy().to_lowercase(), entry))
        .collect::<Vec<_>>();
    let code = inside_code
        || entries
            .iter()
            .any(|(name, _)| CODE_FILES.contains(&name.as_str()));
    let looked = entries.len();
    for (name, entry) in entries {
        // On Windows this is part of the listing: no file is opened for it. A link or junction is neither a file
        // nor a folder here; a OneDrive folder is a folder.
        let Ok(info) = entry.metadata() else {
            continue;
        };
        if info.is_dir() {
            let skipped = SKIP_FOLDERS.contains(&name.as_str())
                || code && BUILT_FOLDERS.contains(&name.as_str())
                || name.starts_with(['.', '$']);
            if !skipped {
                below.push((entry.path(), code));
            }
            continue;
        }
        let Some((stem, extension)) = name.rsplit_once('.') else {
            continue;
        };
        if stem.starts_with("~$")
            || !info.is_file()
            || !(OFFICE.contains(&extension) || !code && OTHER.contains(&extension))
        {
            continue;
        }
        found.push(Found {
            path: entry.path(),
            size: info.file_size(),
            changed: ticks_since_epoch(info.last_write_time()),
            created: ticks_since_epoch(info.creation_time()),
        });
    }
    (found, below, looked)
}

/// Every document below `roots`, nearest first: one level of folders after the other, several folders at once.
fn documents(roots: &[PathBuf]) -> Vec<Found> {
    let mut found = Vec::new();
    let mut looked = 0;
    let mut level: Vec<(PathBuf, bool)> = roots.iter().map(|root| (root.clone(), false)).collect();
    while !level.is_empty() && looked < MAX_LOOKED_AT {
        let mut next = Vec::new();
        for (documents, below, entries) in
            at_once(&level, |(folder, code)| look_in(folder, *code))
        {
            looked += entries;
            found.extend(documents);
            next.extend(below);
        }
        level = next;
    }
    found
}

/// Do the same to every item, on a few threads, and keep the order.
fn at_once<T: Sync, R: Send>(items: &[T], work: impl Fn(&T) -> R + Sync) -> Vec<R> {
    if items.len() < THREADS {
        return items.iter().map(work).collect();
    }
    let work = &work;
    std::thread::scope(|scope| {
        let workers = items
            .chunks(items.len().div_ceil(THREADS))
            .map(|part| scope.spawn(move || part.iter().map(work).collect::<Vec<_>>()))
            .collect::<Vec<_>>();
        workers
            .into_iter()
            .flat_map(|worker| match worker.join() {
                Ok(done) => done,
                Err(panic) => std::panic::resume_unwind(panic),
            })
            .collect()
    })
}

/// Others may read it, and nothing else. A file open in another program for writing cannot be held that way: then
/// that program already decides who writes, and this keeps it from being removed or renamed.
fn hold(path: &Path) -> Option<File> {
    let open = |share| {
        OpenOptions::new()
            .access_mode(FILE_READ_DATA)
            .share_mode(share)
            .custom_flags(FILE_FLAG_OPEN_NO_RECALL)
            .open(path)
    };
    open(FILE_SHARE_READ)
        .or_else(|_| open(FILE_SHARE_READ | FILE_SHARE_WRITE))
        .ok()
}

fn hold_all(paths: Vec<PathBuf>) -> HashMap<String, Option<File>> {
    // The first time a file is opened the antivirus reads it; several at once keep that short.
    at_once(&paths, |path| (key(path), hold(path)))
        .into_iter()
        .collect()
}

fn made_by_smara(record: &Path) -> HashMap<String, Made> {
    std::fs::read_to_string(record.join("made.jsonl"))
        .unwrap_or_default()
        .lines()
        .filter_map(|line| serde_json::from_str::<Made>(line).ok())
        .map(|made| (made.path.clone(), made))
        .collect()
}

/// When the oldest command that is still running began. Each one keeps a file that disappears with it.
fn oldest_running(record: &Path) -> Option<u64> {
    std::fs::read_dir(record)
        .ok()?
        .flatten()
        .filter_map(|entry| {
            let name = entry.file_name().to_string_lossy().into_owned();
            name.strip_prefix("running-")?.split('-').next()?.parse().ok()
        })
        .min()
}

fn mark_running(record: &Path) -> Option<File> {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()?
        .as_nanos()
        / 100;
    OpenOptions::new()
        .write(true)
        .create_new(true)
        .access_mode(FILE_GENERIC_WRITE | DELETE)
        .share_mode(FILE_SHARE_READ | FILE_SHARE_DELETE)
        .custom_flags(FILE_FLAG_DELETE_ON_CLOSE)
        .open(record.join(format!("running-{now}-{}", std::process::id())))
        .ok()
}

impl Originals {
    /// `released` is an edit the owner said yes to: nothing is held for it, and what is theirs is still theirs after it.
    pub(super) fn keep(record: PathBuf, roots: Vec<PathBuf>, released: bool) -> Self {
        let made = made_by_smara(&record);
        let running = oldest_running(&record);
        let marker = mark_running(&record);
        let owners: Vec<PathBuf> = documents(&roots)
            .into_iter()
            .filter(|file| {
                let ours = made
                    .get(&key(&file.path))
                    .is_some_and(|made| made.size == file.size && made.changed == file.changed);
                // Another command of Smara's is still at work and made this one since it began.
                let being_made = running.is_some_and(|began| file.created >= began);
                !ours && !being_made
            })
            .map(|file| file.path)
            .collect();
        let held = if released {
            owners.iter().map(|path| (key(path), None)).collect()
        } else {
            hold_all(owners)
        };
        Self {
            record,
            roots,
            held,
            _running: marker,
        }
    }

    pub(super) fn any(&self) -> bool {
        self.held.values().any(Option::is_some)
    }

    /// The command has ended: what is there now and was not held is Smara's.
    pub(super) fn note_what_was_made(&self) {
        let known = made_by_smara(&self.record);
        let mut lines = String::new();
        for file in documents(&self.roots) {
            let path = key(&file.path);
            if self.held.contains_key(&path)
                || known
                    .get(&path)
                    .is_some_and(|made| made.size == file.size && made.changed == file.changed)
            {
                continue;
            }
            let made = Made {
                path,
                size: file.size,
                changed: file.changed,
            };
            if let Ok(line) = serde_json::to_string(&made) {
                lines.push_str(&line);
                lines.push('\n');
            }
        }
        if !lines.is_empty()
            && let Ok(mut record) = OpenOptions::new()
                .create(true)
                .append(true)
                .open(self.record.join("made.jsonl"))
        {
            let _ = record.write_all(lines.as_bytes());
        }
    }
}

/// The folders to look after: what the command may write, without its temporary folders.
pub(super) fn project_folders(writable: &[String], env: &[String]) -> Vec<PathBuf> {
    let temporary = env
        .iter()
        .filter_map(|entry| entry.split_once('='))
        .filter(|(name, _)| name.eq_ignore_ascii_case("TEMP") || name.eq_ignore_ascii_case("TMP"))
        .filter_map(|(_, value)| std::fs::canonicalize(value).ok())
        .collect::<Vec<_>>();
    writable
        .iter()
        .map(PathBuf::from)
        .filter(|path| {
            path.is_dir()
                && std::fs::canonicalize(path).is_ok_and(|real| !temporary.contains(&real))
        })
        .collect()
}

#[cfg(test)]
#[path = "originals_tests.rs"]
mod tests;
