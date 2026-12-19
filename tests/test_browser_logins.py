"""Each chat's Smara browser window starts with the sign-ins of Smara's profile, and the owner can wipe them all.
Synthetic fakes only: no real browser, no network."""
import asyncio
import json
import os

import pytest

from smara import managed_browser, native_browser_control, native_profiles

pytestmark = pytest.mark.skipif(os.name != "nt", reason="the copied sign-ins are kept with Windows DPAPI")

COOKIE = {"name": "sessionid", "value": "synthetic-session-value", "domain": ".example.test", "path": "/"}


@pytest.fixture
def protected(monkeypatch):
    monkeypatch.setattr(native_profiles, "protect", lambda value: "P:" + value[::-1])
    monkeypatch.setattr(native_profiles, "unprotect", lambda value: value.removeprefix("P:")[::-1])


class Page:
    url = "about:blank"
    def set_default_timeout(self, value): pass
    def on(self, event, handler): pass
    def is_closed(self): return False


class Context:
    def __init__(self, cookies=()):
        self.cookies = list(cookies)
    async def storage_state(self): return {"cookies": self.cookies, "origins": [{"origin": "https://example.test", "localStorage": []}]}
    def on(self, event, handler): pass
    async def new_page(self): return Page()
    async def close(self): pass


class Browser:
    def __init__(self):
        self.options = []
    async def new_context(self, **options):
        self.options.append(options)
        return Context()


def test_a_second_chats_window_starts_with_the_profiles_sign_ins(tmp_path, protected):
    first = managed_browser.ManagedBrowser(tmp_path / "a", executable_path="none", profile_dir=tmp_path / "playwright-profile")
    first.shared = Context([COOKIE])
    asyncio.run(first._save_logins(force=True))
    saved = (tmp_path / "playwright-profile-logins.dat").read_text(encoding="ascii")
    assert "synthetic-session-value" not in saved                     # kept protected, never in plain text

    second = managed_browser.ManagedBrowser(tmp_path / "b", executable_path="none", profile_dir=tmp_path / "playwright-profile")
    second.browser = Browser()                                        # the profile is busy: this chat got a fresh window
    asyncio.run(second._create(None, None))
    assert second.browser.options[0]["storage_state"] == {"cookies": [COOKIE], "origins": []}
    assert second.browser.options[0]["accept_downloads"] is True


def test_saving_is_throttled_and_a_window_without_a_profile_keeps_nothing(tmp_path, protected):
    browser = managed_browser.ManagedBrowser(tmp_path / "a", executable_path="none", profile_dir=tmp_path / "playwright-profile")
    browser.shared = Context([COOKIE])
    asyncio.run(browser._save_logins())
    first = (tmp_path / "playwright-profile-logins.dat").stat().st_mtime_ns
    browser.shared = Context([])
    asyncio.run(browser._save_logins())                               # within 30 s: not rewritten
    assert (tmp_path / "playwright-profile-logins.dat").stat().st_mtime_ns == first
    bare = managed_browser.ManagedBrowser(tmp_path / "c", executable_path="none")
    bare.browser = Browser()
    asyncio.run(bare._create(None, None))
    assert "storage_state" not in bare.browser.options[0]             # tests and other callers start fresh, as before


def test_an_unreadable_copy_starts_a_fresh_window_instead_of_failing(tmp_path, protected):
    (tmp_path / "playwright-profile-logins.dat").write_text("not-protected-data", encoding="ascii")
    browser = managed_browser.ManagedBrowser(tmp_path / "a", executable_path="none", profile_dir=tmp_path / "playwright-profile")
    browser.browser = Browser()
    asyncio.run(browser._create(None, None))
    assert "storage_state" not in browser.browser.options[0]


def test_clearing_smaras_browser_data_removes_the_profile_and_the_copied_sign_ins(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state" / "desktop.json"))
    import smara.native_runtime as runtime
    monkeypatch.setattr(runtime, "runtime_home", lambda: tmp_path / "runtime")
    profile = tmp_path / "runtime" / "playwright-profile"
    (profile / "Default").mkdir(parents=True)
    (profile / "Default" / "Cookies").write_text("synthetic")
    (tmp_path / "runtime" / "playwright-profile-logins.dat").write_text("synthetic")
    sessions = tmp_path / "state" / "browser-sessions"
    sessions.mkdir(parents=True)
    (sessions / "open.json").write_text(json.dumps({"id": "open", "closed": False, "pid": 1, "process_created": 0}))
    monkeypatch.setattr(native_browser_control, "alive", lambda value: True)
    with pytest.raises(ValueError, match="Close Smara's browser first"):
        native_browser_control.clear_browser_data()
    assert profile.exists()
    monkeypatch.setattr(native_browser_control, "alive", lambda value: False)
    native_browser_control.clear_browser_data()
    assert not profile.exists() and not (tmp_path / "runtime" / "playwright-profile-logins.dat").exists()
    native_browser_control.clear_browser_data()                       # nothing left to clear is fine
