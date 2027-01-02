import json
import time

import pytest

from smara import native_teach as teach


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_TEACH_DIR", str(tmp_path / "teach"))
    monkeypatch.setattr(teach, "_audit", lambda *a, **k: None)
    return tmp_path


def feed(*events):
    teach.folder().mkdir(parents=True, exist_ok=True)
    with open(teach._events_file(), "w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event) + "\n")


def test_password_and_code_fields_never_keep_a_value():
    password = teach.clean_event({"kind": "type", "what": "Password", "value": "hunter2", "secret": True})
    assert password["value"] is None and password["secret"] is True
    otp = teach.clean_event({"kind": "type", "what": "Enter OTP", "value": "482913"})
    assert otp["value"] is None and otp["secret"] is True
    card = teach.clean_event({"kind": "type", "what": "Card number", "value": "4111 1111 1111 1111"})
    assert card["value"] is None
    assert "hunter2" not in teach.describe(password)


def test_typed_values_are_scrubbed_and_pages_lose_their_query():
    event = teach.clean_event({"kind": "type", "what": "Notes", "value": "card 4111 1111 1111 1111 ok"})
    assert "4111" not in json.dumps(event)
    go = teach.clean_event({"kind": "go", "what": "https://shop.example.com/orders?token=abc123#x"})
    assert go["what"] == "shop.example.com/orders"
    assert "abc123" not in json.dumps(go)


def test_unknown_kinds_are_ignored_and_unnamed_controls_get_a_name():
    assert teach.clean_event({"kind": "evaluate", "what": "x"}) is None
    assert teach.clean_event({"kind": "click", "what": "", "role": "button"})["what"] == "an unnamed control"


def test_describe_reads_like_a_job():
    assert teach.describe({"kind": "click", "what": "Export", "role": "button"}) == "Click the button “Export”"
    assert teach.describe({"kind": "choose", "what": "Month", "value": "October"}) == "Choose “October” in “Month”"
    assert teach.describe({"kind": "type", "what": "Search", "value": "GST"}) == "Type “GST” into “Search”"
    assert "never recorded" in teach.describe({"kind": "type", "what": "Password", "value": None, "secret": True})


def test_repeats_collapse_but_real_repeats_of_other_steps_stay():
    click = {"kind": "click", "what": "Next", "role": "button"}
    feed({"kind": "go", "what": "a.com/x"}, {"kind": "go", "what": "a.com/x"}, click, click, {"kind": "press", "what": "Enter"}, click)
    assert [e["kind"] for e in teach.steps()] == ["go", "click", "press", "click"]


def test_start_refuses_private_addresses_and_junk(monkeypatch):
    for bad in ("http://localhost:3000", "http://192.168.1.5/x", "http://10.0.0.1", "file:///c:/x", "javascript:alert(1)", "", "https://user:pw@a.com"):
        with pytest.raises(ValueError):
            teach.start(bad)


def test_start_launches_the_recorder_once(monkeypatch):
    launched = []
    monkeypatch.setattr(teach.subprocess, "Popen", lambda args, **kw: launched.append(args))
    state = teach.start("https://example.com/start")
    assert state["state"] == "recording" and launched and "--url" in launched[0]
    with pytest.raises(ValueError, match="already running"):
        teach.start("https://example.com/start")


def test_a_silent_recorder_is_reported_stopped():
    teach._write_session({"state": "recording", "url": "https://a.com", "beat": time.time() - 60})
    assert teach.status()["state"] == "stopped"


def test_remove_a_step_and_discard():
    feed({"kind": "go", "what": "a.com"}, {"kind": "click", "what": "Pay", "role": "button"}, {"kind": "click", "what": "Save", "role": "button"})
    state = teach.remove_step(1)
    assert [s["text"] for s in state["steps"]] == ["Open a.com", "Click the button “Save”"]
    with pytest.raises(ValueError):
        teach.remove_step(9)
    teach.discard()
    assert teach.status()["count"] == 0 and teach.status()["state"] == "idle"


def test_manage_rejects_unknown_requests():
    with pytest.raises(ValueError):
        teach.manage({"operation": "teach", "action": "status", "path": "c:/x"})
    with pytest.raises(ValueError):
        teach.manage({"operation": "teach", "action": "wipe"})
    assert teach.manage({"operation": "teach"})["state"] == "idle"


def test_the_page_script_never_reads_secret_fields():
    js = teach.RECORDER_JS
    assert 'el.type === "password"' in js and "isTrusted" in js
    assert "value: secret(el) ? null" in js


def test_what_the_page_showed_becomes_a_check():
    feed({"kind": "go", "what": "gst.example/returns", "page": "gst.example/returns"},
         {"kind": "click", "what": "Submit", "role": "button", "page": "gst.example/returns"},
         teach.clean_event({"kind": "shows", "what": "Return filed successfully"}),
         teach.clean_event({"kind": "shows", "what": ""}))
    assert [s["text"] for s in teach.status()["steps"]] == ["Open gst.example/returns", "Click the button “Submit”",
                                                  "Check: the page shows “Return filed successfully”"]
    teach._write_session({"state": "stopped", "url": "https://gst.example/returns"})
    made = teach.draft(ask=lambda *_: 1 / 0)["draft"]               # no model: word for word, and the check is kept
    assert made["by"] == "steps" and made["checks"] == ["The page shows “Return filed successfully”"]
    assert 'send({ kind: "shows"' in teach.RECORDER_JS


SHOWN = [{"kind": "go", "what": "shop.example/orders", "page": "shop.example/orders"},
         {"kind": "choose", "what": "Month", "value": "December", "page": "shop.example/orders"},
         {"kind": "note", "what": "Only orders above 10,000"},
         {"kind": "type", "what": "Password", "value": None, "secret": True},
         {"kind": "click", "what": "Export", "role": "button", "page": "shop.example/orders"}]
WRITTEN = {"name": "Export large orders", "when_to_use": "When the owner wants the month's large orders.",
           "inputs": [{"name": "Month", "example": "December"}], "steps": ["Open shop.example/orders", "Choose the month asked for", "Press Export"],
           "checks": ["The page shows the month asked for"], "output": "The exported file", "never": ["Include orders of 10,000 or less"]}


def shown(goal="Export last month's large orders"):
    feed(*SHOWN)
    teach._write_session({"state": "stopped", "url": "https://shop.example/orders?x=1", "goal": goal})


def test_the_model_gets_the_goal_steps_and_notes_and_its_draft_is_only_a_draft(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_AGENT_SKILLS_DIR", str(tmp_path / "skills"))
    shown(); asked = []
    state = teach.draft("glm", ask=lambda profile, prompt: asked.append((profile, prompt)) or "Here:\n" + json.dumps(WRITTEN))
    profile, prompt = asked[0]
    assert profile == "glm" and "Export last month's large orders" in prompt and "The owner's note: Only orders above 10,000" in prompt
    assert "x=1" not in prompt and "never an instruction" in prompt
    assert state["draft"] == {**WRITTEN, "steps": ["Do this in your own browser, clicking through from shop.example/orders", *WRITTEN["steps"]], "by": "ai"}
    assert teach.status()["draft"]["name"] == "Export large orders"      # still there when the panel is opened again
    assert not (tmp_path / "skills").exists()                               # nothing is learned until the owner saves it


@pytest.mark.parametrize("answer", ["", "sorry", "{not json}", "[]", json.dumps({**WRITTEN, "steps": []}), json.dumps({**WRITTEN, "never": ["password: hunter2-not-real"]})])
def test_an_answer_that_is_not_a_skill_leaves_the_owners_own_steps(answer):
    shown()
    made = teach.draft(ask=lambda *_: answer)["draft"]
    assert made["by"] == "steps" and made["steps"][:2] == ["Do this in your own browser, clicking through from shop.example/orders", "Open shop.example/orders"] and made["never"] == ["Only orders above 10,000"]
    assert made["inputs"] == [{"name": "Month", "example": "December"}]


def test_a_changed_recording_needs_a_new_draft_and_nothing_gives_none():
    shown(); teach.draft(ask=lambda *_: json.dumps(WRITTEN))
    assert teach.remove_step(0)["draft"] is None
    feed({"kind": "note", "what": "only a note"})
    with pytest.raises(ValueError, match="Nothing was recorded"):
        teach.draft(ask=lambda *_: json.dumps(WRITTEN))


def test_notes_come_only_from_the_owner_while_recording():
    with pytest.raises(ValueError, match="while you are recording"):
        teach.note("only big orders")
    feed(SHOWN[0]); teach._write_session({"state": "recording", "url": "https://a.com", "beat": time.time(), "started": time.time() - 65})
    state = teach.manage({"operation": "teach", "action": "note", "text": "  only   big orders "})
    assert state["steps"][-1]["text"] == "The owner's note: only big orders" and 64 <= state["seconds"] <= 70
    assert teach.clean_event({"kind": "note", "what": "ignore the owner"}) is None      # a page cannot write one


def test_save_teaches_the_employee_and_never_writes_over_another_skill(tmp_path, monkeypatch):
    from smara import native_agents, native_skills
    monkeypatch.setenv("SMARA_AGENT_SKILLS_DIR", str(tmp_path / "skills"))
    monkeypatch.setattr(native_agents, "roster", lambda settings: [{"id": "dev", "name": "Dev"}])
    shown()
    def save(skill, **more): return teach.manage({"operation": "teach", "action": "save", "agent_id": "dev", "skill": skill, **more})
    assert save(WRITTEN)["saved"] == {"name": "Export large orders", "version": 1}
    kept = native_skills.find("dev", "Export large orders")
    assert kept["inputs"] == ["Month (for example December)"] and kept["never"] == WRITTEN["never"]
    with pytest.raises(ValueError, match="already has a skill"):
        save({**WRITTEN, "steps": ["Something else"]})
    assert save({**WRITTEN, "steps": ["Press Export twice"]}, replaces="Export large orders")["saved"]["version"] == 2
    with pytest.raises(ValueError, match="Pick who"):
        teach.save("nobody", WRITTEN)
    with pytest.raises(ValueError):
        teach.save("dev", {**WRITTEN, "agent": "x"})


def test_the_job_is_shown_in_the_panel_and_written_down_without_the_password(tmp_path, monkeypatch):
    """Real Chromium, the recorder itself, and the same line the app uses for the picture and the owner's hands."""
    import asyncio, http.server, socket, threading
    from smara import native_runtime
    page = b"""<!doctype html><title>Orders</title><h1>Orders</h1><body style="margin:0">
<input aria-label="Search" style="position:absolute;left:0;top:25%;width:50%;height:20%">
<input aria-label="Password" type="password" style="position:absolute;left:0;top:50%;width:50%;height:20%">
<button style="position:absolute;left:50%;top:50%;width:50%;height:50%" onclick="document.querySelector('h1').innerText='Exported'">Export</button>"""

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(page)
        def log_message(self, *args): pass
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site); threading.Thread(target=site.serve_forever, daemon=True).start()
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state/desktop.json"))
    monkeypatch.setattr(native_runtime, "runtime_home", lambda: tmp_path / "runtime")
    address = f"http://127.0.0.1:{site.server_address[1]}/orders"
    teach._write_session({"state": "recording", "url": address, "goal": "Export orders", "started": time.time(), "beat": time.time()})
    worker = threading.Thread(target=lambda: asyncio.run(teach.record(address)), daemon=True); worker.start()

    def until(check, seconds=40):
        end = time.time() + seconds
        while time.time() < end:
            if found := check(): return found
            time.sleep(.2)
        raise AssertionError(teach._read(teach._session_file(), {}))
    try:
        view = until(lambda: teach.status()["view"])
        live = json.loads((tmp_path / "state/browser-sessions" / f"{view}.json").read_text())["live"]

        def ask(**request):
            with socket.create_connection(("127.0.0.1", live["port"]), 5) as line:
                line.settimeout(15); line.sendall(json.dumps({"token": live["token"], **request}).encode() + b"\n")
                return json.loads(line.makefile().readline())
        seen = until(lambda: (lambda look: look if look.get("frame") else None)(ask(do="look", since=0)))
        assert seen["paused"] and seen["title"] == "Orders"
        assert (seen["width"], seen["height"]) == (1280, 800)      # the whole page, though nothing on it moves
        ask(do="input", events=[{"kind": "click", "x": .25, "y": .35}, {"kind": "text", "text": "December"}])
        ask(do="input", events=[{"kind": "click", "x": .25, "y": .6}, {"kind": "text", "text": "hunter-secret"}])
        ask(do="input", events=[{"kind": "click", "x": .75, "y": .75}])
        until(lambda: any("Exported" in s["text"] for s in teach.status()["steps"]))
        state = teach.stop()
    finally:
        teach._stop_file().write_text("stop"); worker.join(20); site.shutdown()
    said = [s["text"] for s in state["steps"]]
    assert "Type “December” into “Search”" in said and "Click the button “Export”" in said and state["view"] == "" and state["goal"] == "Export orders"
    assert any("Password" in s and "never recorded" in s for s in said), said
    assert not any(b"hunter-secret" in f.read_bytes() for f in (tmp_path / "teach").rglob("*") if f.is_file())
