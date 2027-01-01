"""A task the owner sends from their phone becomes a goal on this PC; its approvals, code questions and result go back."""
import json

import httpx

from smara import native_goals, native_hosted
from smara.native_goals import GoalStore


class Server:
    """The hosted side, as far as the PC can see it."""
    def __init__(self):
        self.tasks = [{"task_id": "t-1", "task": "Download the October GST return PDF"}]
        self.calls, self.answers = [], []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content or b"{}")
        self.calls.append((path, body))
        if request.headers.get("authorization") != "Bearer dev-token":
            return httpx.Response(401)
        if path == "/smara/bridge/tasks/next":
            return httpx.Response(200, json=self.tasks.pop(0) if self.tasks else {})
        if path == "/smara/bridge/tasks/answers":
            out, self.answers = self.answers, []
            return httpx.Response(200, json={"answers": out})
        return httpx.Response(200, json={"ok": True})

    def sent(self, suffix):
        return [b for p, b in self.calls if p.endswith(suffix)]


def setup(tmp_path, monkeypatch):
    store = GoalStore(tmp_path / "goals.sqlite")
    server = Server()
    http = httpx.Client(transport=httpx.MockTransport(server))
    conn = native_hosted.HostedConnector(store, http, "https://ai.example.com/smara", "dev-token")
    monkeypatch.setattr(conn, "defaults", lambda: {"workspace": str(tmp_path), "profile_id": "synthetic"})
    monkeypatch.setattr(native_goals, "operate",
                        lambda req, store: store.action({k: v for k, v in req.items() if k not in ("use_apps",)} | {"use_apps": True}))
    return store, server, conn


def test_a_phone_task_runs_as_a_goal_and_its_approval_and_result_go_back(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    assert conn.pick_up(wait=0)
    started = server.sent("/t-1/started")
    goal_id = started[0]["goal_id"]
    goal = store.claim()
    assert goal["id"] == goal_id and "GST return" in goal["spec"]["objective"] and goal["spec"]["sandbox"] == "workspace-write"
    assert goal["spec"]["from_phone"] is True               # the engine then refuses to lift the sandbox for this task, whatever the server answers

    request_id = store.pending(goal, {"id": 15, "method": "item/commandExecution/requestApproval", "params": {"command": ["dir", "C:\\Reports"]}})
    conn.relay()
    asked = server.sent("/t-1/ask")
    assert asked == [{"request_id": request_id, "summary": "run a command on your PC. Smara recognised no delete, change or internet step in it, but it cannot "
                      "check every effect." + chr(10) * 2 + "Full command: dir C:\\Reports"}]

    server.answers = [{"task_id": "t-1", "request_id": request_id, "kind": "approval", "answer": "allow"}]
    assert conn.apply_answers() == 1
    assert store.consume_response(goal, request_id)["result"] == {"decision": "accept"}

    store.finish(store.get(goal_id) | {"lease": goal["lease"]}, {"summary": "Saved GSTR3B_Oct.pdf in Downloads"}, "ready_for_review", "")
    conn.relay()
    result = server.sent("/t-1/result")
    assert result and result[0]["state"] == "done" and "GSTR3B_Oct.pdf" in result[0]["summary"]
    conn.relay()
    assert len(server.sent("/t-1/result")) == 1                   # reported once


def test_a_code_question_is_asked_in_the_chat_and_the_reply_answers_it(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()
    request_id = store.pending(goal, {"id": 16, "method": "item/tool/requestUserInput", "params": {
        "questions": [{"id": "otp", "header": "Login", "question": "Enter the OTP sent to your phone for the GST portal"}]}})
    conn.relay()
    ask = server.sent("/t-1/ask")[0]
    assert ask["kind"] == "otp" and "OTP" in ask["summary"]
    server.answers = [{"task_id": "t-1", "request_id": request_id, "kind": "otp", "answer": "482913"}]
    conn.apply_answers()
    assert store.consume_response(goal, request_id)["result"] == {"answers": {"otp": {"answers": ["482913"]}}}


def test_a_phone_task_that_runs_out_of_work_asks_the_owner_and_carries_on(tmp_path, monkeypatch):
    from smara.native_budget import BudgetLimitError
    import pytest
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()
    assert goal["spec"]["max_requests"] == native_hosted.STEPS                 # a phone task gets a real allowance
    for _ in range(native_hosted.STEPS):
        store.reserve(goal, 100_000)                                            # ~one desktop model step each
    with pytest.raises(BudgetLimitError):
        store.reserve(goal, 100_000)
    store.finish(store.get(goal["id"]) | {"lease": goal["lease"]}, {"summary": "Cycle interrupted before the final checkpoint."},
                 "paused", "Cumulative goal inference budget reached; extend its limits before resuming")
    conn.relay()                                                                # the first time it simply carries on, with no card
    assert not server.sent("/t-1/ask") and store.get(goal["id"])["state"] == "queued"
    goal = store.claim()
    store.finish(store.get(goal["id"]) | {"lease": goal["lease"]}, {"summary": ""}, "paused", "Cumulative goal budget reached")
    conn.relay()
    ask = server.sent("/t-1/ask")
    assert len(ask) == 1 and ask[0]["request_id"].startswith("budget:") and "Keep going?" in ask[0]["summary"]
    assert not server.sent("/t-1/result")                                       # not reported as failed

    server.answers = [{"task_id": "t-1", "request_id": ask[0]["request_id"], "kind": "approval", "answer": "allow"}]
    conn.apply_answers()
    again = store.get(goal["id"])
    assert again["state"] == "queued" and again["spec"]["max_requests"] == native_hosted.STEPS + native_hosted.EXTRA
    goal = store.claim()
    store.reserve(goal, 100_000)                                                # it can work again

    store.finish(store.get(goal["id"]) | {"lease": goal["lease"]}, {"summary": ""}, "paused", "Cumulative goal budget reached")
    conn.relay()
    second = server.sent("/t-1/ask")[-1]
    server.answers = [{"task_id": "t-1", "request_id": second["request_id"], "kind": "approval", "answer": "deny"}]
    conn.apply_answers()
    result = server.sent("/t-1/result")
    assert result and result[0]["state"] == "failed" and "you chose to stop it" in result[0]["summary"]
    assert "Cycle interrupted" not in result[0]["summary"]


def test_a_failed_task_says_why_in_plain_words(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()
    store.finish(store.get(goal["id"]) | {"lease": goal["lease"]}, {"summary": "Cycle interrupted before the final checkpoint."},
                 "blocked", "The project folder is no longer available")
    conn.relay()
    text = server.sent("/t-1/result")[0]["summary"]
    assert "The project folder is no longer available" in text and "Cycle interrupted" not in text


def _finish_with(tmp_path, monkeypatch, checkpoint):
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()
    store.finish(store.get(goal["id"]) | {"lease": goal["lease"]}, checkpoint, "ready_for_review", "")
    conn.relay()
    return goal, server.sent("/t-1/result")[0]["summary"]


def test_a_result_that_points_at_evidence_reaches_the_phone_with_it(tmp_path, monkeypatch):
    rows = [f"2026-11-2{i} | File | report{i}.pdf | {i}00 bytes" for i in range(5)]
    _, text = _finish_with(tmp_path, monkeypatch, {
        "summary": "Listing succeeded. The newest entries are in evidence below, newest first.",
        "evidence": rows + ["PowerShell process exited with code 0; the command was read-only"]})
    assert all(row in text for row in rows) and "exited with code" not in text


def test_a_one_line_note_over_many_recorded_results_gets_them(tmp_path, monkeypatch):
    rows = [f"process{i} PID {i} CPU {i}.0" for i in range(12)]
    _, text = _finish_with(tmp_path, monkeypatch, {"summary": "Returned the top 12 processes by CPU.", "evidence": rows})
    assert all(row in text for row in rows)


def test_a_complete_reply_is_sent_as_written(tmp_path, monkeypatch):
    complete = "It is a Udyam registration certificate. I left the ID numbers out, as you asked."
    _, text = _finish_with(tmp_path, monkeypatch, {"summary": complete, "evidence": ["Page 1 shows number UDYAM-XX-00-0000000"]})
    assert text == complete


def test_a_reply_carrying_its_own_list_below_is_not_repeated(tmp_path, monkeypatch):
    listed = "The files are listed below:@one.pdf@two.pdf@three.pdf".replace("@", chr(10))
    _, text = _finish_with(tmp_path, monkeypatch, {"summary": listed, "evidence": ["Ran Get-ChildItem"]})
    assert text == listed


def test_a_long_result_is_cut_on_a_whole_line_and_saved_in_full(tmp_path, monkeypatch):
    rows = chr(10).join(f"row {i:04d} " + "x" * 40 for i in range(200))
    goal, text = _finish_with(tmp_path, monkeypatch, {"summary": rows, "evidence": ["observed"], "outputs": ["dues.xlsx"]})
    saved = tmp_path / f"phone-result-{goal['id'][:8]}.txt"
    assert len(text) <= native_hosted.PHONE_CHARS and str(saved) in text and "Files on your PC: dues.xlsx" in text
    assert text.split(chr(10) * 2)[0].endswith("x" * 40)
    assert "row 0199" in saved.read_text(encoding="utf-8-sig")


def test_phone_tasks_say_the_summary_is_the_reply(tmp_path, monkeypatch):
    store, _, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    assert '"summary" is the whole reply' in store.claim()["spec"]["objective"]


def test_no_project_or_model_tells_the_owner_instead_of_failing_silently(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(conn, "defaults", lambda: None)
    conn.pick_up(wait=0)
    assert server.sent("/t-1/result")[0]["state"] == "failed" and store.claim() is None


def test_signed_out_pc_does_not_poll(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_BRIDGE_HOME", str(tmp_path / "bridge"))
    assert native_hosted.credentials() is None                     # never signed in
    (tmp_path / "bridge").mkdir()
    (tmp_path / "bridge" / "config.json").write_text(json.dumps({"server": "https://ai.example.com/smara", "token": "dev-token"}))
    assert native_hosted.credentials() == ("https://ai.example.com/smara", "dev-token")
    import hashlib
    (tmp_path / "bridge" / "status.json").write_text(json.dumps({"signed_out": True,
                                                                 "signed_out_for": hashlib.sha256(b"dev-token").hexdigest()[:16]}))
    assert native_hosted.credentials() is None


def test_phone_tasks_get_their_own_project_and_the_owners_selection_stays(tmp_path, monkeypatch):
    from smara import native_management
    from pathlib import Path
    monkeypatch.setattr(native_management, "settings_path", lambda: tmp_path / "native-settings.json")
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "desktop.json"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    mine = tmp_path / "shop"; mine.mkdir()
    native_management.manage({"operation": "add_project", "workspace": str(mine), "label": "shop"})
    native_management.manage({"operation": "save_project_options", "workspace": str(mine),
                              "options": {"tools_enabled": True, "workers_enabled": False, "browser_origins": ["*"]}})
    phone = native_hosted.phone_project()
    prefs = native_management.preferences()
    assert Path(prefs["workspace"]).resolve() == mine.resolve()                   # the owner's project is still selected
    entry = next(p for p in prefs["projects"] if p["workspace"] == phone)
    assert entry["label"] == "Phone tasks" and entry["options"]["browser_origins"] == ["*"]
    assert native_hosted.phone_project() == phone and len(prefs["projects"]) == 2  # created once


def test_phone_tasks_get_the_browser_even_when_the_owners_project_has_none(tmp_path, monkeypatch):
    from smara import native_management
    from pathlib import Path
    monkeypatch.setattr(native_management, "settings_path", lambda: tmp_path / "native-settings.json")
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "desktop.json"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    mine = tmp_path / "shop"; mine.mkdir()
    native_management.manage({"operation": "add_project", "workspace": str(mine), "label": "shop"})
    phone = native_hosted.phone_project()
    entry = next(p for p in native_management.preferences()["projects"] if p["workspace"] == phone)
    assert entry["options"]["browser_origins"] == ["*"] and entry["options"]["tools_enabled"] is True


def test_the_packaged_app_runs_the_browser_helper_without_python(tmp_path):
    """`smara-desktop.exe --browser-bridge <command>` is the helper inside the app (same entry the packaged exe uses)."""
    import os, subprocess, sys
    from pathlib import Path
    src = Path(native_hosted.__file__).resolve().parents[1]
    out = subprocess.run([sys.executable, "-c", "import sys; from smara.native_management import main; sys.exit(main())",
                          "--browser-bridge", "status"], capture_output=True, text=True, timeout=60,
                         env={**os.environ, "PYTHONPATH": str(src), "SMARA_BRIDGE_HOME": str(tmp_path / "bridge")})
    assert out.returncode == 0 and "Not paired." in out.stdout


def test_a_browsing_task_gets_its_full_step_count_before_asking(tmp_path, monkeypatch):
    """Measured: phone browsing steps were about 170-190 KB each, so the old byte budget asked 'keep working?' after 28 of
    its 40 steps."""
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()
    for _ in range(native_hosted.STEPS):
        store.reserve(goal, 190_000)


def test_stop_from_the_chat_stops_the_task_and_its_jobs_on_this_pc(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()
    goal_id = goal["id"]
    server.answers = [{"task_id": "t-1", "request_id": "cancel:t-1", "kind": "approval", "answer": "deny"}]
    conn.apply_answers()
    assert store.get(goal_id)["state"] in ("stopped", "paused", "failed")
    result = server.sent("/t-1/result")
    assert result and result[0]["state"] == "failed" and "you stopped it from your phone" in result[0]["summary"]
    server.answers = [{"task_id": "t-1", "request_id": "cancel:t-1", "kind": "approval", "answer": "deny"}]
    conn.apply_answers()                                          # a repeat is ignored: the task is no longer this PC's
    assert len(server.sent("/t-1/result")) == 1


def test_the_worker_is_the_link_it_writes_status_respects_pause_and_keeps_the_numbers(tmp_path, monkeypatch):
    """13 Dec 2026: the old browser helper is retired; the phone-task worker writes what Desktop shows."""
    import json as _json
    from smara import native_hosted as nh
    monkeypatch.setenv("SMARA_BRIDGE_HOME", str(tmp_path))
    nh.link_status(online=True, last_poll_at=5.0, signed_out=False)
    nh.link_status(last_poll_at=9.0)
    saved = _json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert saved == {"online": True, "last_poll_at": 9.0, "signed_out": False} and "token" not in saved
    assert not nh.paused_by_owner()
    (tmp_path / "paused").write_text("paused")
    assert nh.paused_by_owner()

    class Reply:
        status_code = 200
        def json(self):
            return {"dues": 3}

    class Http:
        calls = 0
        def get(self, url, headers=None, timeout=None):
            Http.calls += 1
            assert url.endswith("/bridge/overview") and headers["Authorization"] == "Bearer t"
            return Reply()

    conn = type("C", (), {"http": Http(), "server": "https://x", "headers": {"Authorization": "Bearer t"}})()
    at = nh.refresh_overview(conn, 0.0)
    assert _json.loads((tmp_path / "overview.json").read_text(encoding="utf-8"))["dues"] == 3
    assert nh.refresh_overview(conn, at) == at and Http.calls == 1          # at most once a minute
    nh.link_status(online=False, signed_out=True, signed_out_for=nh.token_tag("t"))
    from smara import hosted_login
    assert hosted_login._refused_by_server("t")                              # a refused token is not used again


def test_after_the_last_extension_it_writes_up_what_it_found_before_stopping(tmp_path, monkeypatch):
    """13 Dec 2026: a phone task ended after its extensions with nothing sent. Now it gets one short write-up round."""
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()

    def run_out(goal):
        store.finish(store.get(goal["id"]) | {"lease": goal["lease"]}, {"summary": "Cycle interrupted before the final checkpoint."},
                     "paused", "Cumulative goal inference budget reached; extend its limits before resuming")
        conn.relay()

    run_out(goal)
    run_out(store.claim())                              # the first extension needs no answer
    for _ in range(native_hosted.EXTENSIONS - native_hosted.FREE_EXTENSIONS):          # the owner allows every other one
        ask = server.sent("/t-1/ask")[-1]
        server.answers = [{"task_id": "t-1", "request_id": ask["request_id"], "kind": "approval", "answer": "allow"}]
        conn.apply_answers()
        run_out(store.claim())
    asks = len(server.sent("/t-1/ask"))
    again = store.get(goal["id"])
    assert again["state"] == "queued" and not server.sent("/t-1/result")    # not stopped: it is writing up
    assert any(native_hosted.WRAP_UP == f["text"] for f in store.feedback(goal["id"]))
    final = store.claim()
    store.finish(store.get(goal["id"]) | {"lease": final["lease"]}, {"summary": "PVR Vega City: Rs 450, 7:10 PM"},
                 "paused", "Cumulative goal inference budget reached")
    conn.relay()
    assert len(server.sent("/t-1/ask")) == asks                               # no further "keep going" question
    result = server.sent("/t-1/result")[0]
    assert result["state"] == "failed" and "PVR Vega City: Rs 450" in result["summary"]


def test_near_the_ceiling_it_writes_up_instead_of_asking_for_more_it_cannot_get(tmp_path, monkeypatch):
    """13 Dec 2026: big browsing steps reached the 20 MB ceiling after one extension; a second "keep going" could not work."""
    from smara.native_budget import BudgetLimitError
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()

    def spend_and_run_out(goal):
        try:
            while True:
                store.reserve(goal, 380_000)          # large browsing steps
        except BudgetLimitError:
            pass
        store.finish(store.get(goal["id"]) | {"lease": goal["lease"]}, {"summary": "Cycle interrupted before the final checkpoint."},
                     "paused", "Cumulative goal inference budget reached; extend its limits before resuming")
        conn.relay()

    spend_and_run_out(goal)
    assert not server.sent("/t-1/ask")                                       # while there is room it carries on by itself, once
    assert store.get(goal["id"])["spec"]["max_token_estimate"] <= native_hosted.TOKEN_CAP - native_hosted.WRAP_BYTES
    spend_and_run_out(store.claim())
    assert not server.sent("/t-1/ask")                                       # no question it could not honour
    assert store.get(goal["id"])["state"] == "queued" and not server.sent("/t-1/result")
    assert store.get(goal["id"])["spec"]["max_token_estimate"] <= native_hosted.TOKEN_CAP


def test_a_follow_up_from_the_chat_reaches_the_running_task(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()
    server.answers = [{"task_id": "t-1", "request_id": "note:abc", "kind": "approval",
                       "answer": "Added by the owner after sending: also add the website link"}]
    conn.apply_answers()
    assert [f["text"] for f in store.feedback(goal["id"])] == ["From the owner's chat: Added by the owner after sending: also add the website link"]
    server.answers = [{"task_id": "t-1", "request_id": "note:abc", "kind": "approval", "answer": "again"}]
    conn.apply_answers()                                          # the same note twice is kept once
    assert len(store.feedback(goal["id"])) == 1
    assert server.sent("/t-1/result") == []                      # a note is not an answer that ends anything


def test_a_task_that_leaves_the_last_step_to_the_owner_is_not_called_a_failure(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()
    store.finish(store.get(goal["id"]) | {"lease": goal["lease"]},
                 {"decision": "blocked", "summary": "The email draft is ready in your Gmail, NOT sent.",
                  "next_step": "Read the draft and say send it"}, "blocked", "")
    conn.relay()
    result = server.sent("/t-1/result")[0]
    assert result["state"] == "done" and result["needs_owner"] is True
    assert "NOT sent" in result["summary"] and "What you need to do: Read the draft and say send it" in result["summary"]


def test_stopping_a_phone_task_on_the_pc_says_so_in_plain_words(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()
    store.action({"action": "stop", "id": goal["id"]})
    conn.relay()
    result = server.sent("/t-1/result")[0]
    assert result["state"] == "failed" and "you stopped it in Smara on your PC" in result["summary"]
    assert "needs_owner" not in result


def test_the_pc_asks_for_tasks_saying_it_takes_follow_ups(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    seen = []
    real = conn.post
    monkeypatch.setattr(conn, "post", lambda path, body=None, timeout=15: (seen.append(path), real(path, body, timeout))[1])
    conn.pick_up(wait=0)
    assert "notes=1" in seen[0] and "files=1" in seen[0]


_real_operate = native_goals.operate                          # setup() swaps operate for a stub


def test_the_window_of_another_project_sees_phone_tasks_but_they_never_become_its_current_goal(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    own = tmp_path / "own"
    own.mkdir()
    conn.pick_up(wait=0)                                       # the phone task runs in its own folder (here tmp_path)
    phone = store.claim()
    plain = _real_operate({"action": "list", "workspace": str(own)}, store=store)
    assert plain["goals"] == []                                # unchanged without with_phone
    seen = _real_operate({"action": "list", "workspace": str(own), "with_phone": True}, store=store)
    assert [g["id"] for g in seen["goals"]] == [phone["id"]] and seen["goals"][0]["spec"]["from_phone"] is True
    assert seen["current_goal"] is None                        # it never holds this window's chat


def test_a_job_that_used_swiggy_says_powered_by_in_its_phone_reply(tmp_path, monkeypatch):
    from smara import native_hosted
    monkeypatch.setenv("SMARA_NATIVE_HOME", str(tmp_path))
    day = tmp_path / "sessions" / "2027" / "01" / "01"
    day.mkdir(parents=True)
    session = "01a2cfc0-0000-7000-8000-000000000001"
    (day / f"rollout-2027-01-01T10-00-00-{session}.jsonl").write_text(
        '{"type":"function_call","namespace":"mcp__conn_swiggy_instamart","name":"get_cart"}\n'
        '{"type":"function_call","namespace":"mcp__conn_swiggy_food","name":"get_food_cart"}\n', encoding="utf-8")
    assert native_hosted.swiggy_brands(session) == ["Powered by Swiggy", "Powered by Instamart"]
    assert native_hosted.swiggy_brands("01a2cfc0-0000-7000-8000-000000000002") == []
    assert native_hosted.swiggy_brands("../../etc") == [] and native_hosted.swiggy_brands("") == []
