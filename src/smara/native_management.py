"""Native Desktop metadata/vault management. No legacy execution engine imports."""
from __future__ import annotations
import argparse
import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import uuid
from urllib.parse import urlsplit
from . import native_agents
from .native_profiles import load_profiles, protect, read_object, resolve_credential, resolve_profile_key, state_path, write_object
from .native_search import PROVIDERS, SearchError, probe_search, search_status

PROFILE_FIELDS = {"id", "label", "model", "provider", "base_url", "auth_header", "credential_name", "updated_at", "context_window"}
BYOK_MIN_CONTEXT = 1_000_000     # tokens; a model on the owner's own key must read at least this much
BYOK_EXEMPT_ID = "smara"         # Smara's own model (installed at sign-in, see hosted_login.install_smara_model)


def settings_path():
    return state_path().parent / "native-settings.json"


def vault_path():
    return Path(os.getenv("SMARA_DESKTOP_CREDENTIALS", str(state_path().parent / "credentials.json")))


def folder(value):
    path = Path(str(value))
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Choose an existing absolute project folder")
    return str(path.resolve(strict=True))


def project_options(value, verify=True):
    """Check project options. ``verify=False`` is for reading options that were already checked when they were saved: it
    skips the public-address test, which loads the whole browser stack (about a second) and looks hostnames up on the network.
    The browser start-up checks every site again before a page is opened."""
    if not isinstance(value, dict) or set(value) - {"tools_enabled", "workers_enabled", "browser_origins"}:
        raise ValueError("Invalid project options")
    result = {}
    for field in ("tools_enabled", "workers_enabled"):
        if type(value.get(field, False)) is not bool:
            raise ValueError("Project tool choices must be true or false")
        result[field] = value.get(field, False)
    origins = value.get("browser_origins", [])
    if not isinstance(origins, list):
        raise ValueError("Browser sites must be a list of public origins")
    if origins and verify:
        from .native_browser import configured_origins
        configured_origins(origins)
    result["browser_origins"] = list(dict.fromkeys(origins))
    return result


def preferences():
    saved = read_object(settings_path())
    legacy = read_object(state_path().parent / "desktop-ui.json")
    state = read_object(state_path())
    projects = saved.get("projects")
    if projects is None:
        candidates = [legacy.get("workspace"), state.get("workspace"), *(legacy.get("allowed_roots") or state.get("allowed_roots") or [])]
        projects = []
        for candidate in candidates:
            if isinstance(candidate, str) and Path(candidate).is_absolute() and Path(candidate).is_dir():
                canonical = folder(candidate)
                if not any(os.path.normcase(p["workspace"]) == os.path.normcase(canonical) for p in projects):
                    projects.append({"workspace": canonical, "label": Path(canonical).name or canonical})
    if not isinstance(projects, list) or any(not isinstance(p, dict) or not isinstance(p.get("workspace"), str) or not isinstance(p.get("label"), str) for p in projects):
        raise ValueError("Native project settings are invalid; restore your settings backup")
    projects = [{"workspace": p["workspace"], "label": p["label"],
                 **({"options": project_options(p["options"], verify=False)} if "options" in p else {})} for p in projects]
    _, selected, _ = load_profiles()
    return {"projects": projects, "workspace": saved.get("workspace") or (projects[0]["workspace"] if projects else ""),
            "active_model": selected, "search_provider": saved.get("search_provider") or search_status(protected_only=True).get("provider") or "tavily",
            "site_logins": _site_logins(saved)}


def _site_logins(saved):
    from .native_site_logins import listing
    return listing(saved)


@contextlib.contextmanager
def management_lock():
    """Serialize metadata read/modify/write across Desktop and CLI processes."""
    path = settings_path().parent / "native-management.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b"0"); stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def credential_summaries():
    return [{"name": name, "provider": str(item.get("provider") or "custom"), "updated_at": str(item.get("updated_at") or "")}
            for name, item in sorted(read_object(vault_path()).items()) if isinstance(item, dict)]


def put_credential(name, secret, provider):
    name = str(name).strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,127}", name):
        raise ValueError("Use an uppercase credential alias, such as TAVILY_API_KEY")
    if not isinstance(secret, str) or not secret.strip() or len(secret) > 16384:
        raise ValueError("Enter a credential value of 1..16384 characters")
    records = read_object(vault_path())
    records[name] = {"provider": str(provider)[:40], "protected": protect(secret.strip()), "updated_at": datetime.now(timezone.utc).isoformat()}
    write_object(vault_path(), records)


FIRST_PROJECT = "Smara"


def documents_folder() -> Path:
    """The Documents folder the owner sees in File Explorer. It is often moved into OneDrive, so home\\Documents can be a
    different, hidden-from-view folder. SMARA_DOCUMENTS_DIR points it elsewhere (tests)."""
    override = os.environ.get("SMARA_DOCUMENTS_DIR")
    if override:
        return Path(override)
    if os.name == "nt":
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buffer) == 0 and buffer.value:   # 5 = CSIDL_PERSONAL
            return Path(buffer.value)
    return Path.home() / "Documents"


def _first_project(prefs):
    """Someone new has no project folder selected, and a chat cannot start without one: Send would do nothing. Give them
    Smara's own folder in Documents, made once and selected; they can add their own folders any time. Called under the
    management lock. Returns None when the folder cannot be made, and the app then says what is missing when they send."""
    try:
        root = documents_folder() / FIRST_PROJECT
        root.mkdir(parents=True, exist_ok=True)
        workspace = folder(root)
        kept = [p for p in prefs.get("projects") or [] if os.path.normcase(p["workspace"]) != os.path.normcase(workspace)]
        saved = read_object(settings_path())
        saved.update({"projects": [*kept, {"workspace": workspace, "label": FIRST_PROJECT}], "workspace": workspace})
        write_object(settings_path(), saved)
        return preferences()
    except (OSError, ValueError):
        return None


def bootstrap():
    profiles, _, _ = load_profiles()
    profiles = [{k: v for k, v in profile.items() if k in PROFILE_FIELDS} for profile in profiles]
    from .native_memory import skills_roots, status as memory_status
    from .native_computer import selected as computer_selected
    prefs = preferences()
    if not prefs.get("workspace"):
        prefs = _first_project(prefs) or prefs
    computer = computer_selected(prefs["workspace"]) if prefs["workspace"] else None
    return {"preferences": prefs, "profiles": profiles, "credentials": credential_summaries(), "search": search_status(protected_only=True),
            "memory": memory_status(prefs["workspace"]), "skills_roots": skills_roots(prefs["workspace"]),
            "computer": {"enabled": bool(computer), "expires": computer.get("expires") if computer else None},
            "agents": native_agents.view(read_object(settings_path()))}


def _test_model(request):
    identity = str(request.get("id") or "")
    if not re.fullmatch(r"[a-z0-9_-]{1,48}", identity):
        raise ValueError("Choose a configured model to test")
    with management_lock():
        profiles, _, credentials = load_profiles()
        profile = next((item for item in profiles if item.get("id") == identity), None)
        if profile is None:
            raise ValueError("Choose a configured model to test")
        key = resolve_profile_key(profile, credentials, allow_environment=False)
        from .native_provider import ChatEndpoint, probe_endpoint   # imported here: it pulls in httpx and an HTTP server (~170 ms)
        endpoint = ChatEndpoint(
            str(profile.get("base_url") or ""), str(profile.get("model") or ""), key,
            str(profile.get("auth_header") or "authorization"), profile.get("context_window"),
        )
    return {"kind": "model", **probe_endpoint(endpoint)}


def _test_search():
    readiness = search_status(protected_only=True)
    if not readiness.get("configured"):
        raise ValueError("No readable search key is saved. Add one in Settings → Search & tools.")
    query = "Smara web search connectivity test"
    try:
        result = probe_search(query, count=1)
    except SearchError as exc:
        raise ValueError(str(exc)) from None
    return {"kind": "search", "ok": True, "provider": result["provider"], "query": query,
            "result_count": result["result_count"]}


def manage(request):
    if not isinstance(request, dict) or not isinstance(request.get("operation"), str):
        raise ValueError("Invalid native management request")
    operation = request["operation"]
    if operation == "runtime_health":
        if set(request) - {"operation", "workspace"}:
            raise ValueError("Health inspection accepts only a project")
        from .native_goals import workspace_key
        workspace = request.get("workspace", "")
        if not isinstance(workspace, str) or not workspace or not any(
                workspace_key(project["workspace"]) == workspace_key(workspace) for project in preferences()["projects"]):
            raise ValueError("Choose a registered project")
        from .native_memory import status as memory_status
        return {"search": search_status(protected_only=True), "memory": memory_status(workspace),
                "network_probes": 0, "detail": "Local configuration and sync receipts only; not a live connectivity test"}
    if operation == "agents" and request.get("action") in {"skills", "forget_skill", "share_skill", "run_skill", "skills_learned", "skills_match", "skill_success",
                                                                    "mandates", "mandate_state", "mandate_approve"}:
        from .native_skills import manage as skills
        return skills(request)
    if operation == "agents" and request.get("action") == "list":
        # Read-only: the sidebar refreshes the team after Smara hires or changes someone in chat.
        return {"agents": native_agents.view(read_object(settings_path()))}
    if operation == "hire" and request.get("action") == "list":
        from .native_hire import view as hire_view
        return {"hire": hire_view(read_object(settings_path()))}
    if operation == "client_desk":
        from .crm_desk import manage as client_desk
        return client_desk(request)
    if operation == "background":
        from .native_background import manage as background
        return background(request)
    if operation == "browser_control":
        from .native_browser_control import manage as browser
        return browser(request)
    if operation == "computer_control":
        from .native_computer import manage as computer
        return computer(request)
    if operation == "audit":
        from .agent_audit import manage as audit
        return audit(request)
    if operation == "hosted_memory":
        from .hosted_memory import manage as hosted_memory
        return hosted_memory(request)
    if operation == "connectors":
        from .native_connectors import manage as connectors
        return connectors(request)
    if operation == "teach":
        from .native_teach import manage as teach
        return teach(request)
    if operation == "triggers":
        from .native_triggers import manage as triggers
        return triggers(request)
    if operation == "hosted_login":
        from .hosted_login import manage as hosted_login
        return hosted_login(request)
    if operation == "hosted_approvals":
        from .hosted_approvals import manage as hosted_approvals
        return hosted_approvals(request)
    if operation == "outreach":
        from .native_outreach import operate
        return operate(request.get("outreach") or {})
    if operation == "voice":
        from .native_voice import operate
        return operate(request.get("voice") or {})
    if operation == "goals":
        from .native_goals import operate
        return operate(request.get("goal") or {})
    if operation == "review":
        from .native_changes import operate
        return operate(request.get("review") or {})
    # Explicit provider probes are read-only and are invoked only by Settings
    # after the user accepts the one-request/cost notice. Never run at startup.
    if operation == "test_model":
        return _test_model(request)
    if operation == "test_search":
        return _test_search()
    if operation == "test_memory":
        from .native_memory import probe
        return probe()
    with management_lock():
        if operation == "bootstrap":
            return bootstrap()
        if operation == "resolve_credential":
            # Internal native launch only. Not registered as a UI command.
            return {"secret": resolve_credential(str(request.get("name") or ""))}
        saved = read_object(settings_path())
        prefs = preferences()
        vault_before = None
        if operation == "save_memory":
            from .native_memory import CREDENTIAL, options
            config = options(request.get("memory"))
            existing = options(saved.get("conversation_memory"))
            config["user_id"] = config["user_id"] or existing["user_id"] or "smara-" + uuid.uuid4().hex
            secret = request.get("secret", "")
            if not isinstance(secret, str):
                raise ValueError("Enter a Syntarus project key")
            if secret.strip():
                if not re.fullmatch(r"sk_mem_[A-Za-z0-9_-]{16,200}", secret.strip()):
                    raise ValueError("Enter a Syntarus project key beginning sk_mem_")
                vault_before = read_object(vault_path())
                put_credential(CREDENTIAL, secret, "syntarus")
            if config["enabled"] and not resolve_credential(CREDENTIAL, allow_environment=False):
                raise ValueError("Save a readable Syntarus project key before enabling memory")
            saved["conversation_memory"] = config
        elif operation == "save_outreach":
            from .native_outreach import address, CLIENT_ALIAS, TOKEN_ALIAS
            config = request.get("outreach")
            if not isinstance(config, dict) or set(config) != {"enabled", "client_id", "allowlist", "daily_limit"}:
                raise ValueError("Invalid outreach settings")
            if type(config["enabled"]) is not bool or type(config["daily_limit"]) is not int or not 1 <= config["daily_limit"] <= 20:
                raise ValueError("Choose explicit draft opt-in and a daily cap from 1 to 20")
            client_id = config["client_id"]
            if not isinstance(client_id, str) or len(client_id) > 200 or (client_id and not re.fullmatch(r"[A-Za-z0-9_-]+\.apps\.googleusercontent\.com", client_id)):
                raise ValueError("Use a Google Desktop OAuth client ID")
            if not isinstance(config["allowlist"], list) or len(config["allowlist"]) > 100:
                raise ValueError("Approve at most 100 exact recipient addresses")
            clean = {**config, "allowlist": list(dict.fromkeys(address(a) for a in config["allowlist"]))}
            secret = request.get("client_secret", "")
            if not isinstance(secret, str) or len(secret) > 1000:
                raise ValueError("Invalid Desktop OAuth client secret")
            vault_before = read_object(vault_path())
            previous = saved.get("outreach", {})
            if previous.get("client_id") != client_id:
                records = dict(vault_before); records.pop(TOKEN_ALIAS, None); records.pop(CLIENT_ALIAS, None)
                write_object(vault_path(), records)
            if secret: put_credential(CLIENT_ALIAS, secret, "gmail")
            saved["outreach"] = clean
        elif operation == "add_project":
            workspace = folder(request.get("workspace") or "")
            label = str(request.get("label") or Path(workspace).name or workspace).strip()
            if not label or len(label) > 100:
                raise ValueError("Project name must be 1..100 characters")
            projects = prefs["projects"]
            if not any(os.path.normcase(p["workspace"]) == os.path.normcase(workspace) for p in projects):
                projects.append({"workspace": workspace, "label": label})
            saved.update({"projects": projects, "workspace": workspace})
        elif operation == "select_project":
            workspace = folder(request.get("workspace") or "")
            if not any(os.path.normcase(p["workspace"]) == os.path.normcase(workspace) for p in prefs["projects"]):
                raise ValueError("Add this folder as a project before using it")
            saved.update({"projects": prefs["projects"], "workspace": workspace})
        elif operation == "save_project_options":
            workspace = folder(request.get("workspace") or "")
            if os.path.normcase(workspace) != os.path.normcase(prefs["workspace"]):
                raise ValueError("Select this project before changing its options")
            project = next((p for p in prefs["projects"] if os.path.normcase(p["workspace"]) == os.path.normcase(workspace)), None)
            if project is None:
                raise ValueError("Add this folder as a project before using it")
            project["options"] = project_options(request.get("options"))
            saved["projects"] = prefs["projects"]
        elif operation == "select_model":
            profiles, _, _ = load_profiles()
            identity = str(request.get("id") or "")
            if not any(p.get("id") == identity for p in profiles):
                raise ValueError("Choose a configured model")
            saved["active_model"] = identity
        elif operation == "save_site_login":
            from .native_site_logins import save
            vault_before = read_object(vault_path())
            save(saved, request.get("host", ""), request.get("username", ""), request.get("password"))
        elif operation == "delete_site_login":
            from .native_site_logins import delete
            vault_before = read_object(vault_path())
            delete(saved, request.get("host", ""))
        elif operation == "select_search":
            provider = request.get("provider")
            if provider not in PROVIDERS:
                raise ValueError("Select Tavily, Exa, Serper or Brave")
            saved["search_provider"] = provider
        elif operation == "save_credential":
            provider = str(request.get("provider") or "custom").lower()
            name = str(request.get("name") or "")
            if provider in PROVIDERS and name.upper() != PROVIDERS[provider][1]:
                raise ValueError("Search key alias does not match the selected provider")
            if provider == "syntarus" and name.upper() != "SYNTARUS_API_KEY":
                raise ValueError("Use SYNTARUS_API_KEY for Syntarus conversation memory")
            if provider == "telegram" and (name.upper() != "SMARA_TELEGRAM_BOT_TOKEN" or not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", str(request.get("secret") or "").strip())):
                raise ValueError("Enter the bot token issued by Telegram's BotFather")
            vault_before = read_object(vault_path())
            put_credential(name, request.get("secret"), provider)
            if provider in PROVIDERS:
                saved["search_provider"] = provider
        elif operation == "delete_credential":
            name = str(request.get("name") or "")
            records = read_object(vault_path())
            if name.upper() == "SYNTARUS_API_KEY":
                from .native_memory import options
                vault_before = dict(records)
                for alias in list(records):
                    if alias.upper() == "SYNTARUS_API_KEY":
                        records.pop(alias)
                saved["conversation_memory"] = {**options(saved.get("conversation_memory")), "enabled": False}
            records.pop(name, None)
            write_object(vault_path(), records)
            if name == "SMARA_GMAIL_OAUTH":
                from .native_mail_oauth import health_path
                write_object(health_path(), {"state": "disconnected", "generation": uuid.uuid4().hex})
        elif operation == "save_model":
            profile = request.get("profile")
            if not isinstance(profile, dict):
                raise ValueError("Invalid model profile")
            identity = str(profile.get("id") or "").lower()
            if not re.fullmatch(r"[a-z0-9_-]{1,48}", identity):
                raise ValueError("Model id must be 1..48 letters, digits, hyphens or underscores")
            base = str(profile.get("base_url") or "").strip().rstrip("/")
            parsed = urlsplit(base)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError("Use an HTTP(S) model endpoint without credentials, query or fragment")
            if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError("Remote model endpoints must use HTTPS")
            header = profile.get("auth_header") or "authorization"
            if header not in {"authorization", "api-subscription-key"}:
                raise ValueError("Unsupported model authentication header")
            for field, limit in (("label", 80), ("model", 160), ("provider", 40)):
                if not isinstance(profile.get(field), str) or not profile[field].strip() or len(profile[field]) > limit:
                    raise ValueError("Enter a valid model name, label and provider")
            profiles, _, _ = load_profiles()
            previous = next((p for p in profiles if p.get("id") == identity), None)
            alias = str((previous or {}).get("credential_name") or ("SMARA_MODEL_" + identity.upper().replace("-", "_") + "_API_KEY"))
            context_window = profile.get("context_window", (previous or {}).get("context_window"))
            if context_window is not None and (type(context_window) is not int or not 4096 <= context_window <= 10_000_000):
                raise ValueError("Model context window must be an integer from 4096 to 10000000 tokens")
            # Catch known Sarvam API/model-version mismatches before saving a
            # profile or replacing its protected key.
            from .native_provider import ChatEndpoint
            ChatEndpoint(base, profile["model"].strip(), "", header, context_window)
            # Your own key (BYOK) is for long-context models only: Smara's chats, files and tool results are large, and a
            # small window means constant summarising and lost detail. Smara's own model is set up by sign-in, not here.
            smara_model = identity == BYOK_EXEMPT_ID and base.endswith("/bridge/llm/v1")
            if not smara_model and (context_window is None or context_window < BYOK_MIN_CONTEXT):
                raise ValueError("Your own API key works only with a model that reads at least 1,000,000 tokens (its context "
                                 "window). Enter the model's real context window, for example 1000000 or more.")
            secret = profile.get("api_key") or ""
            if secret:
                alias = alias.strip().upper()  # put_credential stores this exact alias.
                vault_before = read_object(vault_path())
                put_credential(alias, secret, "model:" + profile["provider"])
            elif not previous:
                raise ValueError("Enter a model API key (or a local-server placeholder) for a new profile")
            # Never copy arbitrary input fields, especially api_key, into metadata.
            clean = {field: profile[field].strip() for field in ("label", "model", "provider")}
            clean.update({"id": identity, "base_url": base, "auth_header": header, "credential_name": alias, "updated_at": datetime.now(timezone.utc).isoformat()})
            if context_window is not None:
                clean["context_window"] = context_window
            saved["model_profiles"] = [{k: v for k, v in p.items() if k in PROFILE_FIELDS} for p in profiles if p.get("id") != identity] + [clean]
            # The first model someone saves is the one they mean to use: select it, so a new person is not left with a model they
            # must find in a dropdown before the first message works.
            if not saved.get("active_model") and len(saved["model_profiles"]) == 1:
                saved["active_model"] = identity
        elif operation == "agents":
            before = {item.get("id") for item in saved.get("agents", []) if isinstance(item, dict)}
            native_agents.apply(saved, request)
            if request.get("action") == "save" and isinstance(request.get("agent"), dict):
                # The owner saved this employee's Job & rules themselves (this window, never the model's team tools): their own
                # "don't ask me before …" in it is taken at its word (native_full_auto).
                wanted = str(request["agent"].get("id") or "").strip().lower()
                agent = next((item for item in saved.get("agents", []) if isinstance(item, dict)
                              and (item.get("id") == wanted if wanted else item.get("id") not in before)), None)
                if agent:
                    from .native_full_auto import employee_saved
                    employee_saved(str(agent["id"]), str(agent.get("instructions") or ""))
        elif operation == "hire":
            from . import native_hire
            if request.get("action") == "hire":
                native_hire.hire(saved, request)
            elif request.get("action") == "set_rules":
                native_hire.set_rules(saved, request)
                # The owner typed these rules in the Job panel themselves: their "don't ask me before …" counts (native_full_auto).
                agent = next((item for item in saved.get("agents", []) if isinstance(item, dict) and item.get("id") == request.get("agent_id")), None)
                if agent:
                    from .native_full_auto import employee_saved
                    employee_saved(str(agent["id"]), str(agent.get("instructions") or ""))
            else:
                raise ValueError("Unsupported hire action")
        else:
            raise ValueError("Unsupported native management operation; legacy execution is unavailable")
        if operation != "delete_credential" or name.upper() == "SYNTARUS_API_KEY":
            try:
                write_object(settings_path(), saved)
            except OSError:
                if vault_before is not None:
                    # Do not leave a replaced model key behind when metadata
                    # cannot be saved. Existing protected records stay intact.
                    write_object(vault_path(), vault_before)
                raise
        return bootstrap()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    # Every mode of the packaged engine speaks UTF-8. A frozen program ignores PYTHONIOENCODING and takes the Windows code
    # page, where a dash in a tool's reply is unreadable to the app, a rupee sign stops the tool and Hindi arrives broken.
    from .native_runtime import configure_protocol_stdio
    configure_protocol_stdio(sys.stdin, sys.stdout)
    if args == ["--native-voice"]:
        from .native_voice import serve
        code = serve(sys.stdin, sys.stdout)
        # Leave at once: the thread reading the window's input may still be waiting on it, and Python's normal shutdown
        # would wait on that read (or abort). Every reply has already been written and flushed.
        sys.stdout.flush()
        os._exit(code)
    if args[:1] == ["--native-pdf"]:
        from .native_pdf import main as pdf_main
        return pdf_main(args[1:])
    if args[:1] == ["--native-mail-connect"]:
        from .native_mail_oauth import authorize
        parser = argparse.ArgumentParser(); parser.add_argument("--generation")
        try: authorize(generation=parser.parse_args(args[1:]).generation); return 0
        except Exception: return 1
    if args[:1] == ["--native-teach"]:
        from .native_teach import main as teach_main
        return teach_main(args[1:])
    if args[:1] == ["--native-goals"]:
        from .native_goal_runtime import run
        from .native_goals import GoalStore
        parser = argparse.ArgumentParser()
        parser.add_argument("--store", type=Path)
        return run(GoalStore(parser.parse_args(args[1:]).store))
    if args == ["--native-app-server"]:
        from .native_runtime import serve_bootstrap
        return serve_bootstrap()
    if args[:1] == ["--native-tools"]:
        from .native_tools import main as serve
        return serve(args[1:])
    if args[:1] == ["--native-browser"]:
        from .native_browser import main as serve
        return serve(args[1:])
    if args[:1] == ["--native-docs"]:
        from .native_docs import main as docs_main
        return docs_main(args[1:])
    if args[:1] == ["--native-video"]:
        from .native_video import main as video_main
        return video_main(args[1:])
    if args[:1] == ["--native-team"]:
        from .native_team import main as team_main
        return team_main(args[1:])
    if args[:1] == ["--native-crm"]:
        from .native_crm import main as crm_main
        return crm_main(args[1:])
    if args[:1] == ["--native-export"]:
        from .native_export import main as export_main
        return export_main(args[1:])
    if args[:1] == ["--native-books"]:
        from .native_books import main as books_main
        return books_main(args[1:])
    if args[:1] == ["--native-odoo"]:
        from .native_odoo import main as odoo_main
        return odoo_main(args[1:])
    if args[:1] == ["--native-computer"]:
        from .native_computer import main as computer_main
        return computer_main(args[1:])
    if args[:1] == ["--browser-bridge"]:
        # The PC browser helper (smara_bridge), bundled: no Python needed on the owner's PC.
        from .smara_bridge import main as bridge_main
        sys.argv = [sys.argv[0]] + args[1:]
        return bridge_main()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-manage", action="store_true")
    parsed = parser.parse_args(args)
    if not parsed.native_manage:
        parser.error("Select --native-manage; no legacy executor is available")
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="strict")
    try:
        raw = sys.stdin.read(4_194_305)
        if len(raw) > 4_194_304:
            raise ValueError("Native management request exceeds 4 MB; use a shorter goal or project file references")
        request = json.loads(raw)
        result = manage(request)
        print(json.dumps({"result": result}, ensure_ascii=True))
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        # No raw OS/provider errors or request bodies at this boundary.
        detail = str(exc) if isinstance(exc, ValueError) else "Native settings or credential vault is unavailable; check the local settings backup"
        print(json.dumps({"error": detail}, ensure_ascii=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
