"""No original is lost: every document is copied before Smara's turn, and a copy comes back beside the file, never over it."""
import io
import os
import time
from pathlib import Path

import pytest

from smara import native_backups as nb
from smara import native_docs as nd


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state" / "desktop.json"))
    root = tmp_path / "shop"
    (root / "sales").mkdir(parents=True)
    (root / "sales" / "nov.csv").write_text("a,1\n", encoding="utf-8")
    return root


def change(path: Path, text: str):
    before = path.stat().st_mtime_ns if path.exists() else 0
    path.write_text(text, encoding="utf-8")
    os.utime(path, ns=(max(time.time_ns(), before + 10 ** 9),) * 2)


def test_an_overwritten_file_comes_back_beside_it(project):
    assert nb.back_up(project) == 1
    change(project / "sales" / "nov.csv", "wrong\n")
    listed = nd.call("file_versions", {"path": "sales/NOV.csv"}, str(project))
    assert len(listed["copies"]) == 1 and not any(k.startswith("_") for k in listed["copies"][0])
    saved = nd.call("file_versions", {"path": "sales/nov.csv", "version": 1}, str(project))["saved"]
    assert saved == "sales/nov (earlier copy).csv" and (project / saved).read_text(encoding="utf-8") == "a,1\n"
    assert (project / "sales" / "nov.csv").read_text(encoding="utf-8") == "wrong\n"
    assert nd.call("file_versions", {"path": "sales/nov.csv", "version": 1}, str(project))["saved"] == "sales/nov (earlier copy 2).csv"


def test_a_deleted_file_comes_back_and_only_changes_are_copied(project):
    nb.back_up(project)
    assert nb.back_up(project) == 0
    (project / "sales" / "nov.csv").unlink()
    nb.back_up(project)
    assert nd.call("file_versions", {}, str(project))["files_with_copies"] == ["sales/nov.csv"]
    nd.call("file_versions", {"path": "sales/nov.csv", "version": 1}, str(project))


def test_five_copies_newest_first(project):
    for i in range(7):
        change(project / "sales" / "nov.csv", "x" * (i + 1))
        nb.back_up(project)
    copies = nb.versions(project, "sales/nov.csv")
    assert [c["bytes"] for c in copies] == [6, 5, 4, 3]                    # five are kept; the fifth is the file as it is now
    assert len(list(copies[0]["_file"].parent.glob("*.copy"))) == 5


def test_old_copies_go_but_the_only_copy_of_an_unchanged_file_stays(project, monkeypatch):
    change(project / "gone.csv", "1")
    nb.back_up(project)
    (project / "gone.csv").unlink()
    later = time.time() + 40 * 86400
    monkeypatch.setattr(nb.time, "time", lambda: later)
    nb.back_up(project)
    assert nb.recent(project) == ["sales/nov.csv"]


def test_what_is_left_out(project, monkeypatch):
    for name in ("password list.xlsx", "photo.jpg", "~$nov.xlsx", "node_modules/a.json", ".git/x.txt"):
        (project / name).parent.mkdir(exist_ok=True)
        (project / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(nb, "MAX_FILE", 10)
    (project / "big.csv").write_text("x" * 11, encoding="utf-8")
    nb.back_up(project)
    assert nb.recent(project) == ["sales/nov.csv"]


def test_a_shops_target_folder_is_kept_and_a_code_projects_is_not(project):
    for name in ("Target/2026.xlsx", "app/package.json", "app/dist/made.json"):
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text("x", encoding="utf-8")
    nb.back_up(project)
    assert set(nb.recent(project)) == {"sales/nov.csv", "Target/2026.xlsx", "app/package.json"}


def test_a_missing_copy_or_a_path_outside_is_said_plainly(project):
    with pytest.raises(nd.DocsError, match="no earlier copy"):
        nd.call("file_versions", {"path": "none.csv"}, str(project))
    with pytest.raises(nd.DocsError, match="inside the project"):
        nd.call("file_versions", {"path": "../x.csv"}, str(project))


def test_a_backup_that_fails_never_stops_the_turn(project, monkeypatch):
    monkeypatch.setattr(nb, "back_up", lambda w: 1 / 0)
    nb.before_turn(project)


def test_another_chat_at_work_is_waited_for_and_a_left_lock_is_cleared(project):
    nb.back_up(project)
    lock = nb._home(project) / "busy"
    lock.touch()
    os.utime(lock, (time.time() - 120,) * 2)
    change(project / "sales" / "nov.csv", "zz")
    assert nb.back_up(project) == 1 and not lock.exists()


def test_the_newest_earlier_copy_is_never_the_file_as_it_is_now(project):
    nb.back_up(project)
    change(project / "sales" / "nov.csv", "replaced\n")
    before = nb.versions(project, "sales/nov.csv")
    nb.back_up(project)                                 # the next turn copies the new contents too
    after = nb.versions(project, "sales/nov.csv")
    assert [c["_file"].read_text(encoding="utf-8") for c in after] == ["a,1\n"] and [c["_file"] for c in before] == [c["_file"] for c in after]
    assert nb.put_back(project, "sales/nov.csv", 1).read_text(encoding="utf-8") == "a,1\n"
