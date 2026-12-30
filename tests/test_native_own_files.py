"""A job changing a file it made itself needs no card; everything else about files still asks (29 Dec 2026)."""
import json
import os

import pytest

import scripted_engine as se
from smara.native_ask_policy import NewFolders, OwnFiles
from smara.native_goals import GoalStore
from smara.native_views import ChangedFiles


class Job:
    """What the engine reports while a job edits files, with the disk changing the way the engine would change it."""

    def __init__(self, tmp_path, goal="goal-1"):
        self.project = tmp_path / "project"
        self.project.mkdir(exist_ok=True)
        self.store = GoalStore(tmp_path / "goals.sqlite")
        self.own = OwnFiles(self.store, goal, self.project)
        self.count = 0

    def change(self, name, kind="update", move=None):
        value = {"type": kind, **({"move_path": str(self.project / move)} if move else {})}
        return {"path": str(self.project / name), "kind": value, "diff": ""}

    def ask(self, *changes, **extra):
        """The engine's two messages before an edit: the item, then the request for the owner's OK."""
        self.count += 1
        item = {"id": f"call-{self.count}", "type": "fileChange", "changes": list(changes), "status": "inProgress"}
        self.own.observe({"method": "item/started", "params": {"threadId": "t", "item": item}})
        self.item = item
        return self.own.covers({"threadId": "t", "itemId": item["id"], **extra})

    def apply(self, text="written by the job", status="completed"):
        if status == "completed":
            for change in self.item["changes"]:
                path, moved = change["path"], change["kind"].get("move_path")
                if change["kind"]["type"] == "delete":
                    os.remove(path)
                    continue
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(text)
                if moved:
                    os.replace(path, moved)
        self.own.observe({"method": "item/completed", "params": {"threadId": "t", "item": {**self.item, "status": status}}})

    def make(self, name):
        assert self.ask(self.change(name, "add")) is False      # creating a file always asks
        self.apply()


@pytest.fixture
def job(tmp_path):
    return Job(tmp_path)


def test_a_file_the_job_made_can_be_changed_again_without_asking(job):
    job.make("video/reel.html")
    for text in ("second draft", "third draft"):
        assert job.ask(job.change("video/reel.html")) is True
        job.apply(text)
    assert job.ask(job.change("video/reel.html", "add")) is True      # the engine's "add" rewriting its own file whole


def test_a_file_that_was_already_there_still_asks_even_after_the_job_rewrote_it(job):
    (job.project / "prices.csv").write_text("the owner's prices", encoding="utf-8")
    assert job.ask(job.change("prices.csv")) is False
    job.apply()
    assert job.ask(job.change("prices.csv")) is False
    (job.project / "notes.md").write_text("the owner's notes", encoding="utf-8")
    assert job.ask(job.change("notes.md", "add")) is False            # "add" over an existing file does not make it the job's
    job.apply()
    assert job.ask(job.change("notes.md")) is False


def test_once_someone_else_changes_the_file_it_asks_again_and_a_yes_starts_over(job):
    job.make("plan.md")
    (job.project / "plan.md").write_text("the owner's own wording", encoding="utf-8")
    assert job.ask(job.change("plan.md")) is False
    job.apply("the job's new version, after the owner said yes")
    assert job.ask(job.change("plan.md")) is True


def test_deleting_moving_and_mixed_edits_still_ask(job):
    job.make("a.py")
    job.make("b.py")
    (job.project / "theirs.py").write_text("x = 1", encoding="utf-8")
    assert job.ask(job.change("a.py", "delete")) is False
    assert job.ask(job.change("a.py", move="c.py")) is False
    assert job.ask(job.change("a.py"), job.change("b.py")) is True
    assert job.ask(job.change("a.py"), job.change("theirs.py")) is False
    assert job.ask(job.change("a.py"), job.change("new.py", "add")) is False
    assert job.ask(*[job.change("a.py")] * 45, job.change("theirs.py")) is False      # every change is checked, however many
    assert job.ask(job.change("a.py"), grantRoot=str(job.project)) is False


def test_a_refused_creation_is_not_the_jobs_and_a_deleted_file_is_forgotten(job):
    assert job.ask(job.change("draft.md", "add")) is False
    job.apply(status="declined")
    (job.project / "draft.md").write_text("made by someone else later", encoding="utf-8")
    assert job.ask(job.change("draft.md")) is False
    job.make("temp.py")
    assert job.ask(job.change("temp.py", "delete")) is False
    job.apply()
    (job.project / "temp.py").write_text("written by the job", encoding="utf-8")
    assert job.ask(job.change("temp.py")) is False


@pytest.mark.parametrize("name", ["../outside.txt", ".git/hooks/pre-commit", "AppData/Roaming/Startup/run.bat", "secrets/keys.txt", "api_key.txt"])
def test_places_outside_the_project_or_holding_settings_or_keys_always_ask(job, name):
    job.make(name)
    assert job.ask(job.change(name)) is False


def test_the_record_survives_a_restart_and_belongs_to_one_job(tmp_path):
    first = Job(tmp_path)
    first.make("report.md")
    again = Job(tmp_path)
    assert again.ask(again.change("report.md")) is True
    other = Job(tmp_path, goal="goal-2")
    assert other.ask(other.change("report.md")) is False


def test_dismissing_a_job_forgets_its_files(tmp_path):
    store = GoalStore(tmp_path / "goals.sqlite")
    identity = store.action({"action": "create", "objective": "x", "success_criteria": "y", "workspace": str(tmp_path), "profile_id": "p"})
    identity = identity["id"] if isinstance(identity, dict) else identity
    with store.connect() as db:
        store.set_meta(db, "own_files:" + identity, {"a": "b"})
    store.action({"action": "stop", "id": identity})
    store.action({"action": "delete", "id": identity})
    with store.connect() as db:
        assert store.meta(db, "own_files:" + identity) is None


def test_the_card_does_not_call_a_file_new_when_it_would_replace_one(tmp_path):
    (tmp_path / "old.txt").write_text("here already", encoding="utf-8")
    changed = ChangedFiles()
    changed.add({"method": "item/started", "params": {"item": {"id": "c", "type": "fileChange", "changes": [
        {"path": str(tmp_path / "old.txt"), "kind": {"type": "add"}}, {"path": str(tmp_path / "new.txt"), "kind": {"type": "add"}}]}}})
    request = {"method": "item/fileChange/requestApproval", "params": {"itemId": "c"}}
    changed.add(request)
    assert [row["kind"] for row in request["params"]["smara_files"]] == ["update", "add"]


class Asked:
    """The engine's messages around one edit that waits for the owner, fed to NewFolders."""

    def __init__(self, project):
        self.folders, self.project, self.count = NewFolders(project), project, 0

    def edit(self, *changes):
        self.count += 1
        self.item = {"id": f"call-{self.count}", "type": "fileChange", "changes": list(changes), "status": "inProgress"}
        self.folders.observe({"method": "item/started", "params": {"threadId": "t", "item": self.item}})
        self.folders.observe({"id": self.count, "method": "item/fileChange/requestApproval", "params": {"threadId": "t", "itemId": self.item["id"]}})
        return self

    def answer(self, decision="accept", identity=None):
        return self.folders.allowed({"id": self.count if identity is None else identity, "result": {"decision": decision}})

    def done(self, status):
        self.folders.observe({"method": "item/completed", "params": {"threadId": "t", "item": {**self.item, "status": status}}})

    def add(self, name):
        return {"path": str(self.project / name), "kind": {"type": "add"}}


def test_an_allowed_new_file_gets_its_missing_folders_and_nothing_else_does(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    asked = Asked(project)
    assert asked.edit(asked.add("Clients/X/GST/2026-12/gstr1.csv")).answer("decline") == []          # the owner said no
    assert not (project / "Clients").exists()
    asked.edit(asked.add("Clients/X/GST/2026-12/gstr1.csv"))
    assert asked.answer(identity=999) == []                                                          # a yes to some other request
    month = project / "Clients" / "X" / "GST" / "2026-12"
    assert asked.answer() == [str(folder) for folder in (month.parent.parent.parent, month.parent.parent, month.parent, month)]
    assert month.is_dir() and not (month / "gstr1.csv").exists()                                     # the file itself is the engine's to write
    assert asked.answer() == []                                                                      # one yes, used once
    moved = {"path": str(project / "a.txt"), "kind": {"type": "update", "move_path": str(project / "old" / "2025" / "a.txt")}}
    assert asked.edit(moved, {"path": str(project / "gone" / "b.txt"), "kind": {"type": "delete"}}).answer() == [
        str(project / "old"), str(project / "old" / "2025")]
    assert not (project / "gone").exists()


@pytest.mark.parametrize("name", ["../outside/x/f.txt", ".git/hooks/x/pre-commit", ".smara/x/y.txt", "AppData/Roaming/Microsoft/x/run.bat",
                                  "secrets/x/keys.txt", "id_rsa/x/f.txt"])
def test_no_folders_outside_the_project_or_in_settings_or_key_folders(tmp_path, name):
    project = tmp_path / "project"
    project.mkdir()
    asked = Asked(project)
    assert asked.edit(asked.add(name)).answer() == []
    assert sorted(path.name for path in tmp_path.rglob("*")) == ["project"]


def test_no_folders_through_a_link_that_leads_out_of_the_project(tmp_path):
    _winapi = pytest.importorskip("_winapi")
    project, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    project.mkdir()
    elsewhere.mkdir()
    _winapi.CreateJunction(str(elsewhere), str(project / "link"))
    asked = Asked(project)
    assert asked.edit(asked.add("link/x/y/f.txt")).answer() == []
    assert list(elsewhere.iterdir()) == []


def test_folders_for_an_edit_that_did_not_happen_go_again_while_empty(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    asked = Asked(project)
    asked.edit(asked.add("a/b/f.txt")).answer()
    asked.done("failed")
    assert not (project / "a").exists()
    asked.edit(asked.add("c/d/f.txt")).answer()
    (project / "c" / "note.txt").write_text("someone else's", encoding="utf-8")
    asked.done("failed")
    assert (project / "c" / "note.txt").exists() and not (project / "c" / "d").exists()              # a folder holding something stays
    asked.edit(asked.add("e/f/f.txt")).answer()
    (project / "e" / "f" / "f.txt").write_text("the engine wrote it", encoding="utf-8")
    asked.done("completed")
    assert (project / "e" / "f" / "f.txt").exists()


def patch(*lines):
    return [("apply_patch", {"input": "\n".join(["*** Begin Patch", *lines, "*** End Patch"])})]


@pytest.mark.skipif(not se.runnable(), reason="needs Windows and the built smara-native.exe (set SMARA_NATIVE_BINARY)")
@pytest.mark.parametrize("mode,cards", [("normal", 3), ("ask", 5)])
def test_a_real_job_asks_to_make_a_file_but_not_to_change_it(tmp_path, monkeypatch, mode, cards):
    """The real engine runs a job with a scripted model: make a file, change it twice, then change and rename one the owner had."""
    from smara.native_goal_runtime import NativeGoalSession, execute_cycle
    from smara.native_provider import ChatEndpoint
    from smara.native_team import JOB_TOKEN_ESTIMATE
    user = tmp_path / "user"
    project = user / "Documents" / "shop"
    project.mkdir(parents=True)
    (project / "prices.txt").write_text("TEA = 20\n", encoding="utf-8")   # the owner's document: the engine holds it except for an allowed edit
    roaming = user / "AppData" / "Roaming" / "Smara"
    (roaming / "native-runtime").mkdir(parents=True)
    (user / "AppData" / "Local").mkdir(parents=True)
    for name, value in {"USERPROFILE": user, "HOME": user, "APPDATA": roaming.parent, "LOCALAPPDATA": user / "AppData" / "Local",
                        "SMARA_DESKTOP_STATE": roaming / "desktop.json", "SMARA_NATIVE_HOME": roaming / "native-runtime",
                        "SMARA_BRIDGE_HOME": tmp_path / "bridge", "SMARA_AUDIT_DIR": tmp_path / "audit",
                        "SMARA_DESKTOP_CREDENTIALS": roaming / "credentials.json"}.items():
        monkeypatch.setenv(name, str(value))
    monkeypatch.setenv("PYTHONPATH", str(se.ROOT / "src"))
    from smara.native_browser_control import set_mode
    from smara.native_originals import ours
    set_mode(mode)
    model = se.ScriptedModel([
        patch("*** Add File: plan.txt", "+one"),
        patch("*** Update File: plan.txt", "@@", "-one", "+two"),
        patch("*** Update File: plan.txt", "@@", "-two", "+three"),
        patch("*** Update File: prices.txt", "@@", "-TEA = 20", "+TEA = 25"),
        patch("*** Update File: prices.txt", "*** Move to: rates.txt", "@@", "-TEA = 25", "+TEA = 30"),
        json.dumps({"decision": "complete", "summary": "Done", "next_step": "", "plan": [], "completed_steps": ["edits"],
                    "evidence": ["files changed"], "outputs": [], "claims": [], "coverage": []}),
    ])
    store = GoalStore(roaming / "native-runtime" / "native-goals.sqlite")
    store.action({"action": "create", "objective": "Make a plan file and update the prices", "success_criteria": "Both files hold the new text",
                  "workspace": str(project), "profile_id": "p", "interval_seconds": 0, "max_cycles": 1, "max_requests": 24, "max_token_estimate": JOB_TOKEN_ESTIMATE,
                  "options": {"tools_enabled": False, "workers_enabled": False, "browser_origins": []}})
    goal = store.claim()
    asked = []
    pending = store.pending

    def owner(current, message):
        identity = pending(current, message)
        asked.append(message["params"].get("smara_files"))
        store.respond(current["id"], identity, True)
        return identity
    monkeypatch.setattr(store, "pending", owner)
    try:
        execute_cycle(store, goal, endpoint=ChatEndpoint(model.base_url, "scripted-model", ""),
                      session_factory=lambda *args: NativeGoalSession(*args, binary=se.native_binary()))
    finally:
        model.close()
    assert (project / "plan.txt").read_text(encoding="utf-8").strip() == "three", store.get(goal["id"])["detail"]
    assert (project / "rates.txt").read_text(encoding="utf-8").strip() == "TEA = 30" and not (project / "prices.txt").exists()
    assert not ours(project / "rates.txt")                  # renamed, and still the owner's
    assert "TEA = 20\n" in [copy.read_text(encoding="utf-8") for copy in (roaming / "file-backups").rglob("*.copy")]
    assert len(asked) == cards, asked
    assert os.path.basename(asked[-1][0]["path"]) == "prices.txt"


@pytest.mark.skipif(not se.runnable(), reason="needs Windows and the built smara-native.exe (set SMARA_NATIVE_BINARY)")
@pytest.mark.parametrize("name", ["GST/gstr1.csv", "GST/2026-12/gstr1.csv", "Clients/Sharma Traders/GST/2026-12/gstr1.csv"])
def test_a_real_job_makes_an_allowed_file_in_folders_that_are_not_there_yet(tmp_path, monkeypatch, name):
    """The owner allows a new file whose folders do not exist yet (30 Dec 2026: a GSTR-1 CSV saved into Clients/X/GST/<month>/
    failed after the owner's yes when two folder levels were missing, and the job still reported Done)."""
    from smara.native_goal_runtime import NativeGoalSession, execute_cycle
    from smara.native_provider import ChatEndpoint
    from smara.native_team import JOB_TOKEN_ESTIMATE
    user = tmp_path / "user"
    project = user / "Documents" / "firm"
    project.mkdir(parents=True)
    roaming = user / "AppData" / "Roaming" / "Smara"
    (roaming / "native-runtime").mkdir(parents=True)
    (user / "AppData" / "Local").mkdir(parents=True)
    for key, value in {"USERPROFILE": user, "HOME": user, "APPDATA": roaming.parent, "LOCALAPPDATA": user / "AppData" / "Local",
                       "SMARA_DESKTOP_STATE": roaming / "desktop.json", "SMARA_NATIVE_HOME": roaming / "native-runtime",
                       "SMARA_BRIDGE_HOME": tmp_path / "bridge", "SMARA_AUDIT_DIR": tmp_path / "audit",
                       "SMARA_DESKTOP_CREDENTIALS": roaming / "credentials.json"}.items():
        monkeypatch.setenv(key, str(value))
    monkeypatch.setenv("PYTHONPATH", str(se.ROOT / "src"))
    from smara.native_browser_control import set_mode
    set_mode("normal")
    model = se.ScriptedModel([
        patch(f"*** Add File: {name}", "+invoice,amount", "+INV-1,1000"),
        json.dumps({"decision": "complete", "summary": "Done", "next_step": "", "plan": [], "completed_steps": ["saved"],
                    "evidence": ["file saved"], "outputs": [], "claims": [], "coverage": []}),
    ])
    store = GoalStore(roaming / "native-runtime" / "native-goals.sqlite")
    store.action({"action": "create", "objective": "Save the sales list as a CSV", "success_criteria": "The CSV is saved",
                  "workspace": str(project), "profile_id": "p", "interval_seconds": 0, "max_cycles": 1, "max_requests": 24, "max_token_estimate": JOB_TOKEN_ESTIMATE,
                  "options": {"tools_enabled": False, "workers_enabled": False, "browser_origins": []}})
    goal = store.claim()
    asked = []
    pending = store.pending

    def owner(current, message):
        identity = pending(current, message)
        asked.append(message["params"].get("smara_files"))
        store.respond(current["id"], identity, True)
        return identity
    monkeypatch.setattr(store, "pending", owner)
    try:
        execute_cycle(store, goal, endpoint=ChatEndpoint(model.base_url, "scripted-model", ""),
                      session_factory=lambda *args: NativeGoalSession(*args, binary=se.native_binary()))
    finally:
        model.close()
    results = model.tool_results()
    assert len(asked) == 1, asked                                    # the new file still asked, once
    assert not any("Failed to create parent directories" in text for text in results), results
    assert (project / name).is_file(), results
    assert (project / name).read_text(encoding="utf-8").splitlines() == ["invoice,amount", "INV-1,1000"]
