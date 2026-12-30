"""Synthetic settings/vault tests, not live-provider acceptance."""
import json
import pytest
from smara import native_management as management
from smara import native_profiles


@pytest.fixture
def setup(tmp_path, monkeypatch):
    state = tmp_path / "desktop.json"
    vault = tmp_path / "credentials.json"
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(state))
    monkeypatch.setenv("SMARA_DESKTOP_CREDENTIALS", str(vault))
    monkeypatch.delenv("SMARA_SEARCH_PROVIDER", raising=False)
    monkeypatch.delenv("SMARA_SEARCH_URL", raising=False)
    monkeypatch.setattr(management, "protect", lambda value: "synthetic-protected:" + value)
    monkeypatch.setattr(native_profiles, "unprotect", lambda value: value.removeprefix("synthetic-protected:"))
    state.write_text(json.dumps({"history": "preserve", "workspace": str(tmp_path)}))
    return tmp_path, state, vault


def test_bootstrap_preserves_original_state_and_hides_unknown_model_fields(setup):
    root, state, _ = setup
    original = {"workspace": str(root), "model_profiles": [{"id": "old", "api_key": "synthetic-sensitive", "label": "Old"}], "history": [1, 2]}
    state.write_text(json.dumps(original))
    value = management.manage({"operation": "bootstrap"})
    assert json.loads(state.read_text()) == original
    assert "synthetic-sensitive" not in json.dumps(value)
    assert value["preferences"]["projects"] == [{"workspace": str(root), "label": root.name}]


def test_runtime_health_is_local_project_bound_and_never_returns_credentials(setup, monkeypatch):
    root, _, _ = setup
    monkeypatch.setattr(management, "_test_search", lambda: pytest.fail("No network health probe"))
    value = management.manage({"operation": "runtime_health", "workspace": str(root)})
    assert value["network_probes"] == 0 and not value["memory"]["enabled"]
    assert "credentials" not in value and "profiles" not in value
    with pytest.raises(ValueError, match="registered"):
        management.manage({"operation": "runtime_health", "workspace": str(root / "other")})
    with pytest.raises(ValueError, match="only a project"):
        management.manage({"operation": "runtime_health", "workspace": str(root), "probe": True})


def test_goal_management_uses_registered_project_model_and_shared_ledger(setup):
    root, _, _ = setup
    management.manage({"operation": "save_model", "profile": {"id": "goal-fixture", "label": "Synthetic goal model", "provider": "local", "model": "synthetic", "base_url": "http://127.0.0.1:9999/v1", "api_key": "local-fixture", "context_window": 1_000_000}})
    management.manage({"operation": "save_project_options", "workspace": str(root), "options": {"tools_enabled": True}})
    request = {"action": "create", "workspace": str(root), "profile_id": "goal-fixture", "objective": "Inspect the fixture", "success_criteria": "Show evidence"}
    goal = management.manage({"operation": "goals", "goal": request})
    assert goal["state"] == "queued" and goal["spec"]["sandbox"] == "read-only"
    assert goal["spec"]["tools_enabled"] is True
    from smara.native_goals import GoalStore
    shared = GoalStore()
    assert shared.get(goal["id"])["spec"]["success_criteria"] == "Show evidence"
    with pytest.raises(ValueError, match="configured model"):
        management.manage({"operation": "goals", "goal": {**request, "profile_id": "unknown"}})


def test_invalid_telegram_token_does_not_write_the_vault(setup):
    _, _, vault = setup
    before = vault.read_bytes() if vault.exists() else None
    with pytest.raises(ValueError, match="BotFather"):
        management.manage({"operation": "save_credential", "name": "SMARA_TELEGRAM_BOT_TOKEN", "provider": "telegram", "secret": "synthetic-invalid-token"})
    assert (vault.read_bytes() if vault.exists() else None) == before


def test_project_registration_canonical_dedup_and_no_cross_project_access(setup):
    root, state, _ = setup
    second = root / "project स्मारा 😀"
    second.mkdir()
    first = management.manage({"operation": "add_project", "workspace": str(second), "label": "Coding"})
    assert first["preferences"]["workspace"] == str(second.resolve())
    second_result = management.manage({"operation": "add_project", "workspace": str(second / "."), "label": "Duplicate"})
    assert len(second_result["preferences"]["projects"]) == 2
    not_registered = root / "not registered"
    not_registered.mkdir()
    with pytest.raises(ValueError, match="Add this folder"):
        management.manage({"operation": "select_project", "workspace": str(not_registered)})
    assert json.loads(state.read_text())["history"] == "preserve"


def test_project_options_survive_switch_and_bootstrap_without_cross_project_inheritance(setup):
    root, state, _ = setup
    other = root / "second"
    other.mkdir()
    management.manage({"operation": "add_project", "workspace": str(other)})
    options = {"tools_enabled": True, "workers_enabled": True,
               "browser_origins": ["https://docs.python.org", "https://docs.python.org"]}
    management.manage({"operation": "save_project_options", "workspace": str(other), "options": options})
    management.manage({"operation": "select_project", "workspace": str(root)})
    projects = management.manage({"operation": "bootstrap"})["preferences"]["projects"]
    assert "options" not in next(p for p in projects if p["workspace"] == str(root))
    assert next(p for p in projects if p["workspace"] == str(other))["options"] == {
        **options, "browser_origins": ["https://docs.python.org"]}
    management.manage({"operation": "select_project", "workspace": str(other)})
    assert management.bootstrap()["preferences"]["projects"] == projects
    assert json.loads(state.read_text())["history"] == "preserve"


def test_reading_settings_never_loads_the_browser_stack(setup, monkeypatch):
    """Every settings read is a whole program start. Checking saved browser sites again on each read loaded httpx and asyncio
    (about a second) and looked hostnames up on the network; the sites are checked when they are saved and when a browser starts."""
    import sys
    root, state, _ = setup
    other = root / "second"
    other.mkdir()
    management.manage({"operation": "add_project", "workspace": str(other)})
    management.manage({"operation": "select_project", "workspace": str(other)})
    options = {"tools_enabled": True, "workers_enabled": False, "browser_origins": ["https://docs.python.org"]}
    management.manage({"operation": "save_project_options", "workspace": str(other), "options": options})
    monkeypatch.setitem(sys.modules, "smara.native_browser", None)       # importing it now raises
    projects = management.manage({"operation": "bootstrap"})["preferences"]["projects"]
    assert next(p for p in projects if p["workspace"] == str(other))["options"] == options
    with pytest.raises(ImportError):                                     # saving still goes through the full check
        management.manage({"operation": "save_project_options", "workspace": str(other), "options": options})


@pytest.mark.parametrize("options", [
    {"tools_enabled": "true"}, {"workers_enabled": 1}, {"sandbox": "none"},
    {"browser_origins": ["http://127.0.0.1"]},
    {"browser_origins": ["https://user:secret@example.com"]},
    {"browser_origins": ["https://example.com/private"]},
    {"browser_origins": "https://example.com"},
])
def test_invalid_project_options_do_not_mutate_saved_settings(setup, options):
    root, _, _ = setup
    before = management.settings_path().read_bytes() if management.settings_path().exists() else None
    with pytest.raises(ValueError):
        management.manage({"operation": "save_project_options", "workspace": str(root), "options": options})
    after = management.settings_path().read_bytes() if management.settings_path().exists() else None
    assert after == before


def test_cannot_change_options_for_an_inactive_project(setup):
    root, _, _ = setup
    other = root / "other"
    other.mkdir()
    management.manage({"operation": "add_project", "workspace": str(other)})
    before = management.settings_path().read_bytes()
    with pytest.raises(ValueError):
        management.manage({"operation": "save_project_options", "workspace": str(root), "options": {"workers_enabled": True}})
    assert management.settings_path().read_bytes() == before


def test_model_and_credential_are_saved_separately_blank_key_edit_reuses_vault(setup):
    root, _, vault = setup
    profile = {"id": "test", "label": "Synthetic", "provider": "local", "model": "synthetic", "base_url": "http://127.0.0.1:9999/v1", "api_key": "synthetic-sensitive", "context_window": 1_000_000}
    result = management.manage({"operation": "save_model", "profile": profile})
    assert "synthetic-sensitive" not in (root / "native-settings.json").read_text()
    assert "api_key" not in result["profiles"][0]
    saved_vault = vault.read_bytes()
    profile.update({"label": "Updated", "api_key": ""})
    result = management.manage({"operation": "save_model", "profile": profile})
    assert result["profiles"][0]["label"] == "Updated"
    assert saved_vault == vault.read_bytes()
    management.manage({"operation": "select_model", "id": "test"})
    assert native_profiles.load_profiles()[1] == "test"


@pytest.mark.parametrize("endpoint", ["https://user:synthetic-secret@example.com/v1", "https://example.com/?key=synthetic", "http://example.com/v1", "file:///private"])
def test_invalid_model_endpoints_do_not_write_credentials(setup, endpoint):
    _, _, vault = setup
    with pytest.raises(ValueError):
        management.manage({"operation": "save_model", "profile": {"id": "a", "label": "a", "provider": "a", "model": "a", "base_url": endpoint, "api_key": "synthetic"}})
    assert not vault.exists()


def test_unreadable_case_alias_does_not_mask_readable_alias(monkeypatch):
    def decrypt(value):
        if value == "bad": raise ValueError("invalid DPAPI blob")
        return "synthetic-readable"
    monkeypatch.setattr(native_profiles, "unprotect", decrypt)
    assert native_profiles.resolve_credential("CaseKey", {"CaseKey": {"protected": "bad"}, "CASEKEY": {"protected": "good"}}) == "synthetic-readable"


def test_legacy_operation_is_rejected(setup):
    with pytest.raises(ValueError, match="legacy execution"):
        management.manage({"operation": "run_terminal_command"})


def test_edit_preserves_model_context_window(setup):
    root, _, _ = setup
    profile = {"id": "test", "label": "Synthetic", "provider": "local", "model": "synthetic", "base_url": "http://127.0.0.1:9/v1", "api_key": "synthetic", "context_window": 2_000_000}
    management.manage({"operation": "save_model", "profile": profile})
    profile.pop("context_window")
    profile["api_key"] = ""
    result = management.manage({"operation": "save_model", "profile": profile})
    assert result["profiles"][0]["context_window"] == 2_000_000


def test_metadata_save_failure_restores_previous_protected_model_key(setup, monkeypatch):
    _, _, vault = setup
    profile = {"id": "test", "label": "Synthetic", "provider": "local", "model": "synthetic", "base_url": "http://127.0.0.1:9/v1", "api_key": "synthetic-old", "context_window": 1_000_000}
    management.manage({"operation": "save_model", "profile": profile})
    original_vault = json.loads(vault.read_text())
    original_settings = management.settings_path().read_bytes()
    write = management.write_object
    def fail_metadata(path, value):
        if path == management.settings_path():
            raise OSError("Synthetic disk failure")
        write(path, value)
    monkeypatch.setattr(management, "write_object", fail_metadata)
    profile["api_key"] = "synthetic-new"
    with pytest.raises(OSError, match="Synthetic disk failure"):
        management.manage({"operation": "save_model", "profile": profile})
    assert json.loads(vault.read_text()) == original_vault
    assert management.settings_path().read_bytes() == original_settings


def test_remove_exact_lowercase_legacy_credential_alias(setup):
    _, _, vault = setup
    vault.write_text(json.dumps({"legacy_key": {"protected": "synthetic"}, "LEGACY_KEY": {"protected": "synthetic-other"}}))
    management.manage({"operation": "delete_credential", "name": "legacy_key"})
    assert json.loads(vault.read_text()) == {"LEGACY_KEY": {"protected": "synthetic-other"}}


def test_key_rotation_uses_new_alias_and_does_not_copy_legacy_plaintext_fields(setup):
    root, state, vault = setup
    old = {"id": "test", "label": "Synthetic", "provider": "local", "model": "synthetic", "base_url": "http://127.0.0.1:9/v1", "credential_name": "legacy_key", "auth_header": "authorization"}
    other = {**old, "id": "other", "api_key": "synthetic-do-not-copy"}
    state.write_text(json.dumps({"model_profiles": [old, other], "workspace": str(root)}))
    vault.write_text(json.dumps({"legacy_key": {"protected": "synthetic-protected:old"}}))
    result = management.manage({"operation": "save_model", "profile": {**old, "api_key": "synthetic-new", "context_window": 1_000_000}})
    updated = next(p for p in result["profiles"] if p["id"] == "test")
    assert updated["credential_name"] == "LEGACY_KEY"
    assert native_profiles.resolve_profile_key(updated, json.loads(vault.read_text())) == "synthetic-new"
    assert "synthetic-do-not-copy" not in management.settings_path().read_text()


def test_saving_search_key_selects_provider_and_keeps_secret_out_of_settings(setup):
    root, _, vault = setup
    result = management.manage({"operation": "save_credential", "name": "TAVILY_API_KEY",
        "provider": "tavily", "secret": "synthetic-tavily-secret"})
    assert result["preferences"]["search_provider"] == "tavily"
    assert result["search"]["configured"] is True
    assert "synthetic-tavily-secret" not in management.settings_path().read_text()
    assert "synthetic-tavily-secret" not in json.dumps(result)
    assert json.loads(vault.read_text())["TAVILY_API_KEY"]["provider"] == "tavily"


def test_search_key_alias_must_match_provider_before_vault_write(setup):
    _, _, vault = setup
    with pytest.raises(ValueError, match="does not match"):
        management.manage({"operation": "save_credential", "name": "EXA_API_KEY",
            "provider": "tavily", "secret": "synthetic-secret"})
    assert not vault.exists()


def test_search_provider_metadata_failure_rolls_back_new_key(setup, monkeypatch):
    _, _, vault = setup
    original_write = management.write_object
    def fail_settings(path, value):
        if path == management.settings_path():
            raise OSError("synthetic metadata failure")
        original_write(path, value)
    monkeypatch.setattr(management, "write_object", fail_settings)
    with pytest.raises(OSError, match="metadata failure"):
        management.manage({"operation": "save_credential", "name": "TAVILY_API_KEY",
            "provider": "tavily", "secret": "synthetic-secret"})
    assert not vault.exists() or json.loads(vault.read_text()) == {}


def test_your_own_key_needs_a_million_token_model_but_smaras_own_model_does_not(setup):
    _, _, vault = setup
    own = {"id": "small", "label": "Small", "provider": "local", "model": "synthetic", "base_url": "http://127.0.0.1:9/v1", "api_key": "synthetic"}
    for window in (None, 131_072, 999_999):
        with pytest.raises(ValueError, match="1,000,000 tokens"):
            management.manage({"operation": "save_model", "profile": {**own, **({} if window is None else {"context_window": window})}})
    assert not vault.exists()                                              # nothing saved, not even the key
    saved = management.manage({"operation": "save_model", "profile": {**own, "context_window": 1_000_000}})
    assert any(p["id"] == "small" for p in saved["profiles"])
    smara = {"id": "smara", "label": "Smara (included)", "provider": "smara", "model": "smara", "api_key": "synthetic-owner",
             "base_url": "https://smara.example.test/smara/bridge/llm/v1", "context_window": 131072}
    assert any(p["id"] == "smara" for p in management.manage({"operation": "save_model", "profile": smara})["profiles"])
    with pytest.raises(ValueError, match="1,000,000 tokens"):              # the name alone does not exempt another endpoint
        management.manage({"operation": "save_model", "profile": {**smara, "base_url": "https://other.example.test/v1"}})


def test_first_saved_model_is_selected_but_a_second_does_not_replace_it(setup):
    """A new person who saves one model should not have to find it in a dropdown; a later model never takes over."""
    first = {"id": "one", "label": "One", "provider": "local", "model": "m", "base_url": "http://127.0.0.1:9999/v1", "api_key": "synthetic-one", "context_window": 1_000_000}
    result = management.manage({"operation": "save_model", "profile": first})
    assert result["preferences"]["active_model"] == "one"
    second = dict(first, id="two", label="Two", api_key="synthetic-two")
    result = management.manage({"operation": "save_model", "profile": second})
    assert result["preferences"]["active_model"] == "one" and len(result["profiles"]) == 2


def test_someone_new_gets_smaras_own_folder_as_their_first_project(tmp_path, monkeypatch):
    """A new install has no project, and without one Send did nothing (Talk then said it could not take the message)."""
    state, documents = tmp_path / "state" / "desktop.json", tmp_path / "My Documents"
    state.parent.mkdir()
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(state))
    monkeypatch.setenv("SMARA_DOCUMENTS_DIR", str(documents))
    first = management.manage({"operation": "bootstrap"})["preferences"]
    made = str((documents / "Smara").resolve())
    assert first["projects"] == [{"workspace": made, "label": "Smara"}] and first["workspace"] == made
    assert (documents / "Smara").is_dir()
    # Made once: the next start reads it back, and a folder the owner adds sits beside it.
    assert management.manage({"operation": "bootstrap"})["preferences"]["projects"] == first["projects"]
    own = tmp_path / "Shop accounts"; own.mkdir()
    added = management.manage({"operation": "add_project", "workspace": str(own)})["preferences"]
    assert [p["label"] for p in added["projects"]] == ["Smara", "Shop accounts"] and added["workspace"] == str(own.resolve())


def test_an_existing_project_list_is_left_alone(setup, monkeypatch):
    root, _, _ = setup
    monkeypatch.setenv("SMARA_DOCUMENTS_DIR", str(root / "Documents"))
    assert management.manage({"operation": "bootstrap"})["preferences"]["projects"] == [{"workspace": str(root), "label": root.name}]
    assert not (root / "Documents").exists()


def test_no_first_project_when_documents_cannot_be_made(tmp_path, monkeypatch):
    state = tmp_path / "state" / "desktop.json"
    state.parent.mkdir()
    blocker = tmp_path / "not a folder"; blocker.write_text("x")
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(state))
    monkeypatch.setenv("SMARA_DOCUMENTS_DIR", str(blocker))
    value = management.manage({"operation": "bootstrap"})["preferences"]
    assert value["projects"] == [] and value["workspace"] == ""
