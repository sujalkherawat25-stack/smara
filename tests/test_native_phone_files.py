"""A file the owner asked for goes from this PC to their chat only after they tap Send, and only that exact file."""
import hashlib
import json
import os
from pathlib import Path

import httpx
import pytest

from smara import agent_audit, native_goals, native_hosted, native_phone_cleanup, native_phone_files, smara_bridge
from smara.native_goals import GoalStore

PDF = b"%PDF-1.4 made-up test document" * 50


class Server:
    """The hosted side, as far as the PC can see it."""
    def __init__(self):
        self.tasks = [{"task_id": "t-1", "task": "Find my test ticket PDF and send it to me"}]
        self.calls, self.answers, self.uploads = [], [], []
        self.offers_files, self.upload_replies = True, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/files/" in path and not path.endswith("/failed"):
            self.uploads.append((path, request.content, request.headers.get("content-type")))
            reply = self.upload_replies.pop(0) if self.upload_replies else (200, {"sent": True})
            if reply == "down":
                raise httpx.ConnectError("no network", request=request)
            return httpx.Response(reply[0], json=reply[1])
        body = json.loads(request.content or b"{}")
        self.calls.append((path, body))
        if path == "/smara/bridge/tasks/next":
            return httpx.Response(200, json=self.tasks.pop(0) if self.tasks else {})
        if path == "/smara/bridge/tasks/answers":
            out, self.answers = self.answers, []
            return httpx.Response(200, json={"answers": out})
        if path.endswith("/result") and body.get("files") and self.offers_files:
            return httpx.Response(200, json={"ok": True, "files_offered": True})
        return httpx.Response(200, json={"ok": True})

    def sent(self, suffix):
        return [b for p, b in self.calls if p.endswith(suffix)]


@pytest.fixture
def pc(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_AUDIT_DIR", str(tmp_path / "audit"))
    home = tmp_path / "home"
    (home / "Downloads").mkdir(parents=True)
    project = home / "Documents" / "Smara phone tasks"
    project.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    store = GoalStore(tmp_path / "goals.sqlite")
    server = Server()
    http = httpx.Client(transport=httpx.MockTransport(server))
    conn = native_hosted.HostedConnector(store, http, "https://ai.example.com/smara", "dev-token")
    monkeypatch.setattr(conn, "defaults", lambda: {"workspace": str(project.resolve()), "profile_id": "synthetic"})
    monkeypatch.setattr(native_goals, "operate",
                        lambda req, store: store.action({k: v for k, v in req.items() if k != "use_apps"} | {"use_apps": True}))
    assert conn.pick_up(wait=0)
    goal = store.claim()
    box = native_phone_files.outbox(str(project), goal["id"])

    class PC:
        pass
    p = PC()
    p.store, p.server, p.conn, p.goal, p.box, p.home, p.project = store, server, conn, goal, box, home, project

    def finish(summary="Found it. It is ready to send.", state="ready_for_review", outputs=()):
        store.finish(store.get(goal["id"]) | {"lease": goal["lease"]}, {"summary": summary, "outputs": list(outputs)}, state, summary)
        conn.relay()
        return server.sent("/t-1/result")[-1]
    p.finish = finish

    def tap(allow):
        server.answers = [{"task_id": "t-1", "request_id": "files:t-1", "kind": "files", "answer": "allow" if allow else "deny"}]
        conn.apply_answers()
    p.tap = tap
    return p


def put(pc, name, data=PDF, original=True):
    """What the task does: a copy in its folder for the phone (with the original left in Downloads)."""
    pc.box.mkdir(parents=True, exist_ok=True)
    (pc.box / name).write_bytes(data)
    if original:
        (pc.home / "Downloads" / name).write_bytes(data)
    return pc.box / name


def log():
    return [json.loads(line) for f in agent_audit.audit_dir().glob("*.desktop.jsonl")
            for line in f.read_text(encoding="utf-8").splitlines() if '"send_to_phone"' in line]


def test_the_shared_folder_named_to_the_task_is_the_one_the_helper_uses(monkeypatch):
    monkeypatch.delenv("SMARA_SHARED_DIR", raising=False)
    assert native_phone_files.shared_folder() == str(smara_bridge.SHARED_DIR)


def test_the_task_is_told_where_to_put_files_and_that_it_cannot_send_them(pc):
    objective = pc.goal["spec"]["objective"]
    assert str(pc.box) in objective and "only if they tap Send" in objective and "never say a file was sent" in objective
    assert native_phone_files.shared_folder() in objective


def test_the_pc_says_it_can_send_files_when_it_asks_for_work(pc):
    seen = []
    pc.conn.post = lambda path, body=None, timeout=15: seen.append(path) or {}
    pc.conn.pick_up(wait=0)
    assert seen == ["/bridge/tasks/next?wait=0&files=1&notes=1&inbox=1"]


def test_nothing_is_uploaded_until_the_owner_taps_send_and_then_exactly_that_file(pc):
    copy = put(pc, "Test Ticket.pdf")
    report = pc.finish(outputs=[f"Send to phone/{pc.goal['id'][:8]}/Test Ticket.pdf"])
    assert report["files"] == [{"name": "Test Ticket.pdf", "size": len(PDF), "sha256": hashlib.sha256(PDF).hexdigest()}]
    assert "Send to phone" not in report["summary"]
    pc.conn.send_files()
    assert not pc.server.uploads and copy.exists()

    pc.tap(True)
    pc.conn.send_files()
    assert pc.server.uploads == [("/smara/bridge/tasks/t-1/files/0", PDF, "application/octet-stream")]
    assert pc.conn.offers() == {} and not copy.exists() and (pc.home / "Downloads" / "Test Ticket.pdf").exists()
    entry = log()[-1]
    assert entry["approval"] == "owner" and "sent to the owner" in entry["outcome"]
    pc.conn.send_files()
    assert len(pc.server.uploads) == 1


def test_dont_send_uploads_nothing_and_keeps_a_file_that_exists_nowhere_else(pc):
    copied = put(pc, "ticket.pdf")
    made = put(pc, "summary the task made.pdf", b"%PDF made by the task", original=False)
    pc.finish()
    pc.tap(False)
    pc.conn.send_files()
    assert not pc.server.uploads and not copied.exists() and made.exists()
    assert {e["approval"] for e in log()} == {"denied"}


def test_a_file_changed_after_the_card_is_not_sent_and_the_owner_is_told(pc):
    copy = put(pc, "ticket.pdf")
    pc.finish()
    copy.write_bytes(PDF.replace(b"test", b"TEST"))              # same size, other bytes
    pc.tap(True)
    pc.conn.send_files()
    assert not pc.server.uploads
    assert "changed or removed" in pc.server.sent("/t-1/files/0/failed")[0]["reason"] and pc.conn.offers() == {}


def test_a_network_problem_is_tried_again_and_the_file_goes_once(pc):
    put(pc, "ticket.pdf")
    pc.finish()
    pc.server.upload_replies = ["down", (502, {"detail": "no"})]
    pc.tap(True)
    for _ in range(3):
        pc.conn.send_files()
        kept = pc.conn.offers()
        if kept:
            pc.conn.save_offer("t-1", {**kept["t-1"], "next": 0})      # as if the wait had passed
    assert len(pc.server.uploads) == 3 and pc.conn.offers() == {} and not pc.server.sent("/t-1/files/0/failed")


def test_after_several_failures_it_gives_up_and_says_so(pc):
    put(pc, "ticket.pdf")
    pc.finish()
    pc.server.upload_replies = [(502, {})] * 20
    pc.tap(True)
    for _ in range(native_phone_files.TRIES + 2):
        pc.conn.send_files()
        kept = pc.conn.offers()
        if kept:
            pc.conn.save_offer("t-1", {**kept["t-1"], "next": 0})
    assert len(pc.server.uploads) == native_phone_files.TRIES and pc.conn.offers() == {}
    assert len(pc.server.sent("/t-1/files/0/failed")) == 1


def test_a_tap_older_than_a_day_gets_a_plain_reason(pc):
    put(pc, "ticket.pdf")
    pc.finish()
    pc.server.upload_replies = [(410, {"detail": "old"})]
    pc.tap(True)
    pc.conn.send_files()
    assert "Ask for the file again" in pc.server.sent("/t-1/files/0/failed")[0]["reason"] and pc.conn.offers() == {}


def test_an_approved_offer_that_can_never_finish_is_dropped_after_two_days(pc):
    put(pc, "ticket.pdf")
    pc.finish()
    pc.tap(True)
    kept = pc.conn.offers()["t-1"]
    pc.conn.save_offer("t-1", {**kept, "at": kept["at"] - 51 * 3600})
    pc.conn.send_files()
    assert pc.conn.offers() == {} and not pc.server.uploads and "two days" in log()[-1]["outcome"]


def test_two_files_are_sent_one_by_one(pc):
    put(pc, "a.pdf")
    put(pc, "b.csv", b"name,amount\nTest,10\n")
    assert [f["name"] for f in pc.finish()["files"]] == ["a.pdf", "b.csv"]
    pc.tap(True)
    pc.conn.send_files()
    assert [u[0].rsplit("/", 1)[1] for u in pc.server.uploads] == ["0", "1"]


def test_keys_programs_hidden_files_folders_and_extras_are_never_offered(pc, monkeypatch):
    for name in (".env", "setup.exe", "token.json", "passwords.kdbx", "key.pem", "run.ps1", ".hidden.txt"):
        put(pc, name, b"made up", original=False)
    (pc.box / "folder").mkdir()
    (pc.box / "empty.pdf").write_bytes(b"")
    monkeypatch.setattr(native_phone_files, "MAX_BYTES", 100)
    put(pc, "big.pdf", b"x" * 101, original=False)
    for i in range(native_phone_files.MAX_FILES + 1):
        put(pc, f"ok{i}.pdf", b"%PDF small", original=False)
    report = pc.finish()
    assert [f["name"] for f in report["files"]] == [f"ok{i}.pdf" for i in range(native_phone_files.MAX_FILES)]
    assert "Not offered for sending" in report["summary"]


def test_a_link_to_somewhere_else_is_not_offered(pc, tmp_path):
    secret = tmp_path / "outside.txt"
    secret.write_text("made up")
    pc.box.mkdir(parents=True)
    try:
        (pc.box / "notes.txt").symlink_to(secret)
    except OSError:
        pytest.skip("this account cannot make links")
    assert "files" not in pc.finish()


@pytest.mark.skipif(os.name != "nt", reason="Windows folder links")
def test_a_task_folder_that_is_really_a_link_to_another_folder_sends_nothing(pc, tmp_path):
    import _winapi
    elsewhere = tmp_path / "private"
    elsewhere.mkdir()
    (elsewhere / "notes.txt").write_text("made up")
    pc.box.parent.mkdir(parents=True)
    _winapi.CreateJunction(str(elsewhere), str(pc.box))
    assert "files" not in pc.finish()
    assert (elsewhere / "notes.txt").exists()


def test_a_task_that_failed_offers_nothing(pc):
    put(pc, "ticket.pdf")
    assert "files" not in pc.finish("It could not finish.", state="blocked")
    assert pc.conn.offers() == {}


def test_an_older_server_that_asks_nothing_gets_nothing(pc):
    pc.server.offers_files = False
    put(pc, "ticket.pdf")
    pc.finish()
    assert pc.conn.offers() == {}
    pc.tap(True)                                   # a stray yes: say so, upload nothing
    pc.conn.send_files()
    assert not pc.server.uploads and "no longer has" in pc.server.sent("/t-1/files/0/failed")[0]["reason"]


def test_an_offer_nobody_answers_lapses(pc):
    copy = put(pc, "ticket.pdf")
    pc.finish()
    kept = pc.conn.offers()["t-1"]
    pc.conn.save_offer("t-1", {**kept, "at": kept["at"] - 26 * 3600})
    pc.conn.send_files()
    assert pc.conn.offers() == {} and not copy.exists() and not pc.server.uploads


def test_a_scanned_pdf_waiting_to_be_sent_does_not_hold_the_task_open(pc):
    """Found with the real model: the copy was listed as an output, failed the layout check (a scan has no text) and the
    task kept running cycle after cycle."""
    from PIL import Image
    from smara.native_outcomes import review, validate_acceptance
    pc.box.mkdir(parents=True)
    Image.new("RGB", (400, 300), "white").save(pc.box / "scan.pdf", "PDF")            # written during the task, no text
    name = f"Send to phone/{pc.goal['id'][:8]}/scan.pdf"
    spec = {"workspace": str(pc.project.resolve()), "task_kind": "general"}
    report = review(spec, {"outputs": [name], "claims": [], "coverage": []}, {"turns": []}, since=pc.goal["created"])
    assert report["passed"] and report["brought_in"] == [name]
    (pc.box / "scan.pdf").unlink()                                       # sent and removed: the result can still be accepted
    validate_acceptance({"spec": spec, "checkpoint": {"outcome": report}})


def test_a_second_copy_of_a_scan_being_sent_does_not_hold_the_task_open_either(pc):
    """Also found with the real model: it kept an extra copy in the project and listed that one too."""
    from PIL import Image, ImageDraw
    from smara.native_outcomes import review
    pc.box.mkdir(parents=True)
    Image.new("RGB", (400, 300), "white").save(pc.box / "scan.pdf", "PDF")
    (pc.project / "scan.pdf").write_bytes((pc.box / "scan.pdf").read_bytes())        # a new date, the same bytes
    spec = {"workspace": str(pc.project.resolve()), "task_kind": "general"}
    check = lambda outputs: review(spec, {"outputs": outputs, "claims": [], "coverage": []}, {"turns": []}, since=pc.goal["created"])
    report = check(["scan.pdf"])
    assert report["passed"] and report["brought_in"] == ["scan.pdf"]
    other = Image.new("RGB", (400, 300), "white")
    ImageDraw.Draw(other).rectangle((10, 10, 200, 200), fill="black")
    other.save(pc.project / "made.pdf", "PDF")                      # not waiting to be sent: still checked as before
    assert not check(["made.pdf"])["passed"]


def test_the_cleanup_leaves_the_copies_waiting_to_be_sent(pc):
    copy = put(pc, "ticket.pdf")
    old = pc.goal["created"] - 3600
    os.utime(copy, (old, old))                      # copied with its old date, which the cleanup otherwise removes
    removed = native_phone_cleanup.clean_up(str(pc.project), pc.goal["created"], "give me my ticket", home=pc.home)
    assert removed == [] and copy.exists()
