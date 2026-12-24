"""The owner's own files are replaced only by file_replace, which asks. The engine half is tested in mxc-sandbox/src/originals_tests.rs,
and the two together in test_native_security_engine.py."""
import json
import os
import sys

import pytest

from smara import native_docs as nd
from smara import native_originals as no


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state" / "desktop.json"))
    root = tmp_path / "Shop"
    root.mkdir()
    (root / "sales.csv").write_text("old")
    return root


def test_a_new_version_takes_the_place_of_the_file_and_the_old_one_can_be_got_back(project):
    new = project / "sales new.csv"
    new.write_text("better")
    no.remember(new)
    done = nd.call("file_replace", {"path": "sales.csv", "new_version": "sales new.csv"}, str(project))
    assert done["replaced"] == "sales.csv" and done["removed"] == "sales new.csv"
    assert (project / "sales.csv").read_text() == "better" and [p.name for p in project.glob("*.csv")] == ["sales.csv"]
    saved = nd.call("file_versions", {"path": "sales.csv", "version": 1}, str(project))["saved"]
    assert (project / saved).read_text() == "old"
    assert no.ours(project / "sales.csv")                        # approved, so Smara may go on working on it


def test_a_new_version_the_owner_supplied_is_not_removed(project):
    (project / "from ca.csv").write_text("better")
    done = nd.call("file_replace", {"path": "sales.csv", "new_version": "from ca.csv"}, str(project))
    assert "removed" not in done and (project / "from ca.csv").is_file()


def test_a_file_is_not_replaced_without_a_copy_or_by_another_type(project, monkeypatch):
    (project / "new.csv").write_text("x")
    (project / "new.txt").write_text("x")
    for wrong in ({"path": "sales.csv", "new_version": "new.txt"}, {"path": "sales.csv", "new_version": "sales.csv"},
                  {"path": "sales.csv", "new_version": "../x.csv"}):
        with pytest.raises(nd.DocsError):
            nd.call("file_replace", wrong, str(project))
    from smara import native_backups
    monkeypatch.setattr(native_backups, "keep_copy", lambda *a: False)
    with pytest.raises(nd.DocsError, match="could not be kept"):
        nd.call("file_replace", {"path": "sales.csv", "new_version": "new.csv"}, str(project))
    assert (project / "sales.csv").read_text() == "old"


def test_a_picture_or_a_large_file_also_gets_a_copy(project, monkeypatch):
    from smara import native_backups as nb
    monkeypatch.setattr(nb, "MAX_FILE", 2)
    (project / "shop.jpg").write_bytes(b"old photo")
    (project / "shop new.jpg").write_bytes(b"new photo")
    nb.back_up(project)
    nd.call("file_replace", {"path": "shop.jpg", "new_version": "shop new.jpg"}, str(project))
    assert any(p.read_bytes() == b"old photo" for p in nb.folder().rglob("*.copy"))


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
def test_a_file_open_in_another_program_is_left_alone_and_says_why(project):
    (project / "new.csv").write_text("x")
    with open(project / "sales.csv"):
        with pytest.raises(nd.DocsError, match="open in another program"):
            nd.call("file_replace", {"path": "sales.csv", "new_version": "new.csv"}, str(project))
    assert sorted(p.name for p in project.iterdir()) == ["new.csv", "sales.csv"]


def test_a_file_smara_made_is_the_owners_again_once_they_change_it(project):
    made = project / "report.csv"
    made.write_text("draft")
    no.remember(made)
    assert no.ours(made)
    made.write_text("the owner corrected this")
    assert not no.ours(made)


def test_a_long_record_keeps_only_what_is_still_as_smara_left_it(project, monkeypatch):
    kept, gone = project / "kept रिपोर्ट.csv", project / "gone.csv"
    for path in (kept, gone):
        path.write_text("x")
        no.remember(path, path)
    gone.unlink()
    monkeypatch.setattr(no, "MAX_RECORD", 1)
    lines = (no.prepare() / "made.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["path"] for line in lines] == [str(kept).lower()]


def test_the_phone_says_what_is_replaced_and_that_a_copy_is_kept():
    from smara.native_hosted import describe_tool
    words = describe_tool({"serverName": "smara_docs", "message": 'Allow the smara_docs MCP server to run tool "file_replace"?',
                           "_meta": {"tool_params": {"path": "sales.xlsx", "new_version": "sales new.xlsx"}}})
    assert "sales.xlsx" in words and "sales new.xlsx" in words and "copy" in words
