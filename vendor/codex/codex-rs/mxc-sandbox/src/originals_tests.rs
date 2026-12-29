use super::Originals;
use super::project_folders;
use pretty_assertions::assert_eq;
use std::fs;
use tempfile::TempDir;

fn places() -> (TempDir, std::path::PathBuf, std::path::PathBuf) {
    let base = TempDir::new().unwrap();
    let (work, record) = (base.path().join("work"), base.path().join("record"));
    fs::create_dir_all(work.join("bills")).unwrap();
    fs::create_dir_all(&record).unwrap();
    (base, work, record)
}

#[test]
fn an_original_can_be_read_and_nothing_else_until_the_command_ends() {
    let (_base, work, record) = places();
    let (sales, bill) = (work.join("sales.xlsx"), work.join("bills").join("1.PDF"));
    fs::write(&sales, "mine").unwrap();
    fs::write(&bill, "mine").unwrap();
    let kept = Originals::keep(record, vec![work.clone()], false);
    fs::write(work.join("new.xlsx"), "new").unwrap();
    assert!(fs::write(&sales, "x").is_err());
    assert!(fs::remove_file(&bill).is_err());
    assert!(fs::rename(&sales, work.join("other.xlsx")).is_err());
    assert!(fs::rename(work.join("new.xlsx"), &sales).is_err());
    assert!(fs::rename(work.join("bills"), work.join("old bills")).is_err());
    assert_eq!(fs::read_to_string(&sales).unwrap(), "mine");
    drop(kept);
    fs::write(&sales, "the owner's own change").unwrap();
}

#[test]
fn what_smara_made_stays_open_to_it_until_the_owner_changes_it() {
    let (_base, work, record) = places();
    let report = work.join("report.xlsx");
    let first = Originals::keep(record.clone(), vec![work.clone()], false);
    fs::write(&report, "draft").unwrap();
    first.note_what_was_made();
    drop(first);
    let second = Originals::keep(record.clone(), vec![work.clone()], false);
    fs::write(&report, "draft two").unwrap();
    second.note_what_was_made();
    drop(second);
    fs::write(&report, "the owner corrected this").unwrap();
    let third = Originals::keep(record, vec![work], false);
    assert!(fs::write(&report, "x").is_err());
    third.note_what_was_made();
    assert!(third.any());
}

#[test]
fn an_edit_the_owner_allowed_changes_their_file_and_it_stays_theirs() {
    let (_base, work, record) = places();
    let (notes, fresh) = (work.join("notes.txt"), work.join("fresh.txt"));
    fs::write(&notes, "mine").unwrap();
    let allowed = Originals::keep(record.clone(), vec![work.clone()], true);
    fs::write(&notes, "mine, with the change I allowed").unwrap();
    fs::write(&fresh, "made by the edit").unwrap();
    allowed.note_what_was_made();
    assert!(!allowed.any());
    drop(allowed);
    let _next = Originals::keep(record, vec![work], false);
    assert!(fs::write(&notes, "x").is_err());
    fs::write(&fresh, "still Smara's").unwrap();
}

#[test]
fn a_file_another_running_command_is_making_is_not_held() {
    let (_base, work, record) = places();
    let first = Originals::keep(record.clone(), vec![work.clone()], false);
    std::thread::sleep(std::time::Duration::from_millis(30));
    fs::write(work.join("part.csv"), "1").unwrap();
    let second = Originals::keep(record.clone(), vec![work.clone()], false);
    fs::write(work.join("part.csv"), "1,2").unwrap();
    drop(second);
    drop(first);
    assert_eq!(fs::read_dir(&record).unwrap().count(), 0);
}

#[test]
fn a_code_project_keeps_its_working_files_writable() {
    let (_base, work, record) = places();
    for name in ["package.json", "README.md", "logo.svg", "prices.xlsx"] {
        fs::write(work.join(name), "a").unwrap();
    }
    let _kept = Originals::keep(record, vec![work.clone()], false);
    fs::write(work.join("README.md"), "b").unwrap();
    fs::write(work.join("logo.svg"), "b").unwrap();
    assert!(fs::write(work.join("prices.xlsx"), "b").is_err());
}

#[test]
fn temporary_folders_are_left_alone() {
    let (base, work, record) = places();
    let env = [format!("Temp={}", record.display())];
    let writable = [work.display().to_string(), record.display().to_string()];
    assert_eq!(project_folders(&writable, &env), vec![work]);
    drop(base);
}

#[test]
fn a_deep_folder_of_many_is_looked_at_and_a_junction_is_not_followed() {
    let (base, work, record) = places();
    for number in 0..40 {
        let folder = work.join(format!("customer {number}")).join("2026");
        fs::create_dir_all(&folder).unwrap();
        fs::write(folder.join("bill.pdf"), "a").unwrap();
    }
    let elsewhere = base.path().join("elsewhere");
    fs::create_dir_all(&elsewhere).unwrap();
    fs::write(elsewhere.join("other.pdf"), "a").unwrap();
    let made = std::process::Command::new("cmd")
        .args(["/c", "mklink", "/J"])
        .args([work.join("link"), elsewhere.clone()])
        .output()
        .unwrap();
    assert!(made.status.success());
    let _kept = Originals::keep(record, vec![work.clone()], false);
    for number in 0..40 {
        let bill = work.join(format!("customer {number}")).join("2026").join("bill.pdf");
        assert!(fs::write(bill, "b").is_err());
    }
    fs::write(elsewhere.join("other.pdf"), "b").unwrap();
}
