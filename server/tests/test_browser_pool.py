"""Smara's cloud browsers are shared by every chat on the server. Found 5 Dec 2026: there were 3 for the whole server and every
web search opens one of its own, so two chats browsing at once were told "too many browser sessions"; a slow page hit a 45 s step
limit that closed the browser, and the chat's next steps then failed with "no open page" without saying where it had been.
Fakes only: no Chromium."""
import asyncio
import time

from src.box import browser_session as bs


class Proc:
    def __init__(self):
        self.done = False

    def poll(self):
        return 0 if self.done else None


def pool(monkeypatch, n=2, **kw):
    started, stopped = [], []

    def start(self, tenant_id=None):
        p = Proc()
        started.append(p)
        return p

    def stop(proc, grace_s=3.0):
        proc.done = True
        stopped.append(proc)
    monkeypatch.setattr(bs.BrowserSessions, "_start", start)
    monkeypatch.setattr(bs.BrowserSessions, "_exchange", lambda self, proc, cmd: {"url": cmd.get("url") or "https://same.example/"})
    monkeypatch.setattr(bs, "stop_worker", stop)
    return bs.BrowserSessions(max_sessions=n, **kw), started, stopped


def test_the_pool_size_comes_from_the_server_setting(monkeypatch):
    monkeypatch.setenv("BROWSER_MAX_SESSIONS", "9")
    assert bs.BrowserSessions().max_sessions == 9
    monkeypatch.setenv("BROWSER_MAX_SESSIONS", "lots")
    assert bs.BrowserSessions().max_sessions == bs.BrowserSessions.DEFAULT_MAX
    monkeypatch.delenv("BROWSER_MAX_SESSIONS")
    assert bs.BrowserSessions().max_sessions == bs.BrowserSessions.DEFAULT_MAX >= 6
    assert bs.BrowserSessions().step_timeout_s >= 90


async def test_a_browser_unused_for_a_while_makes_room_for_a_new_chat(monkeypatch):
    b, started, stopped = pool(monkeypatch, n=2, spare_after_s=60, slot_wait_s=1)
    await b.step("a", {"action": "navigate", "url": "https://a.example/"})
    await b.step("b", {"action": "navigate", "url": "https://b.example/"})
    proc_a, last_a = b._procs["a"]
    b._procs["a"] = (proc_a, last_a - 120)                    # chat a has not touched its page for two minutes
    out = await b.step("c", {"action": "navigate", "url": "https://c.example/"})
    assert out["url"] == "https://c.example/" and stopped == [proc_a] and b.alive("b")
    back = await b.step("a", {"action": "read"})              # chat a is told where it was, to carry on
    assert "https://a.example/" in back["error"] and "navigate there again" in back["error"]


async def test_when_every_browser_is_busy_a_chat_waits_for_one_instead_of_failing(monkeypatch):
    b, started, stopped = pool(monkeypatch, n=1, slot_wait_s=5)
    await b.step("a", {"action": "navigate", "url": "https://a.example/"})

    async def a_finishes():
        await asyncio.sleep(0.6)
        await b.close("a")
    t = time.monotonic()
    out, _ = await asyncio.gather(b.step("search", {"action": "navigate", "url": "https://s.example/"}), a_finishes())
    assert out["url"] == "https://s.example/" and 0.5 < time.monotonic() - t < 4


async def test_only_after_the_wait_is_a_chat_told_the_browsers_are_busy(monkeypatch):
    b, started, stopped = pool(monkeypatch, n=1, slot_wait_s=0.6)
    await b.step("a", {"action": "navigate", "url": "https://a.example/"})
    out = await b.step("c", {"action": "navigate", "url": "https://c.example/"})
    assert "busy with other chats" in out["error"] and b.alive("a")


async def test_a_step_that_times_out_says_which_page_to_open_again(monkeypatch):
    b, started, stopped = pool(monkeypatch, n=2, step_timeout_s=0.3)
    await b.step("a", {"action": "navigate", "url": "https://slow.example/form"})

    def stuck(self, proc, cmd):
        time.sleep(1)
        return {}
    monkeypatch.setattr(bs.BrowserSessions, "_exchange", stuck)
    out = await b.step("a", {"action": "click", "ref": 3})
    assert "timed out" in out["error"] and "https://slow.example/form" in out["error"] and not b.alive("a")
