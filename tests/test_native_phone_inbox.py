"""Files the owner sent in the chat are on this PC before the task that needs them starts."""
import hashlib
from pathlib import Path

import httpx
import pytest

from smara import native_phone_inbox as inbox
from test_native_hosted import Server, setup


def entry(name, data):
    return {"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


class FileServer(Server):
    def __init__(self, files):
        super().__init__()
        self.files = files                       # [(name, bytes)]
        self.tasks = [{"task_id": "t-1", "task": "Save the photos", "chat_files": [entry(*f) for f in files]}]
        self.broken = 0

    def __call__(self, request):
        path = request.url.path
        if path.endswith("/chat-files"):
            return httpx.Response(200, json={"files": [entry(*f) for f in self.files]})
        if "/chat-files/" in path:
            if self.broken:
                self.broken -= 1
                return httpx.Response(502)
            return httpx.Response(200, content=self.files[int(path.rsplit("/", 1)[1])][1])
        return super().__call__(request)


def start(tmp_path, monkeypatch, files):
    store, _, conn = setup(tmp_path, monkeypatch)
    server = FileServer(files)
    conn.http = httpx.Client(transport=httpx.MockTransport(server))
    monkeypatch.setattr(inbox.time, "sleep", lambda s: None)
    return store, server, conn


def test_the_task_starts_with_the_photos_on_the_pc_and_says_where(tmp_path, monkeypatch):
    store, server, conn = start(tmp_path, monkeypatch, [("photo.jpg", b"one"), ("photo-2.jpg", b"two")])
    server.broken = 1                                                   # one hiccup on the way is not a failure
    assert conn.pick_up(wait=0)
    goal = store.claim()
    folder = inbox.folder(str(tmp_path), goal["id"])
    assert [(folder / n).read_bytes() for n in ("photo.jpg", "photo-2.jpg")] == [b"one", b"two"]
    words = goal["spec"]["objective"]
    assert words.index(str(folder / "photo.jpg")) < words.index(str(folder / "photo-2.jpg")) and "Use these copies" in words


def test_a_file_that_cannot_be_had_stops_the_task_before_it_starts(tmp_path, monkeypatch):
    store, server, conn = start(tmp_path, monkeypatch, [("photo.jpg", b"one")])
    server.broken = 99
    assert conn.pick_up(wait=0)
    assert store.claim() is None and "could not get the files" in server.sent("/t-1/result")[0]["summary"]


def test_a_photo_added_while_it_works_is_fetched_and_named_in_the_note(tmp_path, monkeypatch):
    store, server, conn = start(tmp_path, monkeypatch, [("photo.jpg", b"one")])
    conn.pick_up(wait=0)
    goal = store.claim()
    server.files.append(("photo-2.jpg", b"two"))
    server.answers = [{"task_id": "t-1", "request_id": "note:1", "kind": "approval", "answer": "Added by the owner: this one too"}]
    conn.apply_answers()
    with store.connect() as db:
        note = db.execute("SELECT text FROM goal_feedback WHERE goal_id=?", (goal["id"],)).fetchone()["text"]
    assert "this one too" in note and "photo-2.jpg" in note and "photo.jpg\n" not in note      # only the new one
    assert (inbox.folder(str(tmp_path), goal["id"]) / "photo-2.jpg").read_bytes() == b"two"


def test_a_task_without_files_is_told_not_to_hunt_for_them(tmp_path, monkeypatch):
    store, _, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    assert "Do not search the PC" in store.claim()["spec"]["objective"]


def test_names_stay_inside_the_folder_and_damaged_files_are_refused(tmp_path):
    assert [inbox.plain_name(n) for n in ("..\\..\\a.txt", "../../etc/x", "CON.txt", "a:b.txt", "", "बिल 1.pdf")] == \
        ["a.txt", "x", "file-CON.txt", "a_b.txt", "file", "बिल 1.pdf"]
    good = entry("a.txt", b"right")
    inbox.time.sleep, kept = (lambda s: None), inbox.time.sleep
    try:
        with pytest.raises(ValueError, match="damaged"):
            inbox.fetch(lambda p: b"wrong", "t", [good], tmp_path.resolve() / "in")
    finally:
        inbox.time.sleep = kept
    assert list((tmp_path / "in").iterdir()) == []
    with pytest.raises(ValueError, match="too large"):
        inbox.fetch(lambda p: b"", "t", [good | {"size": inbox.MAX_BYTES + 1}], Path(tmp_path) / "in")
