"""The release check opens a page through the code chats and approved clicks use, so a browser step that breaks one layer down
(24 Dec 2026: a setting the app sent was refused and every browser step failed for 15 hours) stops the release instead.
The browser itself is a stand-in with the real one's exact signature: no page is opened and no site is reached."""
import inspect
from types import SimpleNamespace

import pytest

from src import release_check
from src.bridge import device
from src.box import browser_session

PAGE_TEXT = "Privacy. " * 60


class StandInBrowser:
    """Takes exactly what the real BrowserSessions.step takes (checked below), so it cannot accept a setting the real one refuses."""

    def __init__(self, store=None):
        self.calls, self.open = [], set()

    def alive(self, sid):
        return sid in self.open

    async def step(self, sid, args, tenant_id=None, by_person=False, leave="ask", search=False):
        self.calls.append((args["action"], leave, search))
        self.open.add(sid)
        return {"url": args.get("url", "page"), "title": "Privacy", "text": PAGE_TEXT}

    async def close_all(self):
        self.open.clear()


def test_the_stand_in_takes_exactly_what_the_real_browser_takes():
    def shape(fn):
        return [(p.name, p.default) for p in inspect.signature(fn).parameters.values()]

    assert shape(StandInBrowser.step) == shape(browser_session.BrowserSessions.step)


@pytest.fixture
def app(monkeypatch):
    made = []

    def build(store=None):
        made.append(StandInBrowser(store))
        return made[-1]

    monkeypatch.setattr(browser_session, "BrowserSessions", build)
    settings = SimpleNamespace(public_base_url="https://smara.example/smara")
    return SimpleNamespace(state=SimpleNamespace(pool=None, settings=settings, bg=set(), browsers=None)), made


async def test_a_working_browser_passes_and_both_paths_are_used(app):
    app, made = app
    r = release_check.Report()
    await release_check.browser(r, app)
    assert r.failed == []
    assert made[0].calls == [("navigate", "ask", False), ("read", "all", False)]   # a chat step, then an approved one
    assert made[0].open == set()                                                     # closed afterwards


async def test_the_24_dec_break_fails_the_release(app, monkeypatch):
    app, _ = app

    async def router_without_the_new_settings(self, sid, args, tenant_id=None):
        return await self.server.step(sid, args, tenant_id=tenant_id)

    monkeypatch.setattr(device.BrowserRouter, "step", router_without_the_new_settings)
    r = release_check.Report()
    await release_check.browser(r, app)
    assert r.failed == ["cloud browser opens a page (chat step and approved step)"]
    assert "unexpected keyword argument 'leave'" in r.rows[0][2]


async def test_an_empty_page_fails_and_only_smaras_own_site_is_opened(app, monkeypatch):
    app, made = app

    async def blank(self, sid, args, tenant_id=None, by_person=False, leave="ask", search=False):
        self.calls.append(args.get("url"))
        self.open.add(sid)
        return {"url": args.get("url", ""), "text": ""}

    monkeypatch.setattr(StandInBrowser, "step", blank)
    r = release_check.Report()
    await release_check.browser(r, app)
    assert r.failed and "characters read" in r.rows[0][2]
    assert made[0].calls[0] == "https://smara.example/privacy"
