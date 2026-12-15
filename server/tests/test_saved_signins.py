"""Saved sign-ins for Smara's cloud browser: kept encrypted per person (vault), 30 days per site, gone at once on sign-out,
never brought back by a browser that was open before the sign-out. Fakes only: no Chromium, no database."""
import time
from types import SimpleNamespace

from src.box import browser_session as bs
from src.box import saved_sites as ss
from src.box import signin_link

DAY = 86400


def cookie(name, domain, expires=-1):
    return {"name": name, "value": "v", "domain": domain, "path": "/", "expires": expires}


def test_a_site_signed_in_is_listed_and_forgotten_after_thirty_days():
    now = time.time()
    state = ss.merge(ss.empty(), {"cookies": [cookie("sid", ".swiggy.com"), cookie("pref", "news.example")], "origins": []},
                     started_at=now - 60, signed_in="swiggy.com", now=now)
    assert list(state["sites"]) == ["swiggy.com"] and len(state["cookies"]) == 2
    later = ss.tidy(state, now=now + 31 * DAY)
    assert later["sites"] == {} and [c["domain"] for c in later["cookies"]] == ["news.example"]


def test_signing_out_drops_the_site_and_an_older_browser_cannot_bring_it_back():
    now = time.time()
    state = ss.merge(ss.empty(), {"cookies": [cookie("sid", ".zomato.com"), cookie("x", "www.zomato.com")],
                                  "origins": [{"origin": "https://www.zomato.com", "localStorage": [{"name": "t", "value": "1"}]}]},
                     started_at=now - 100, signed_in="zomato.com", now=now - 50)
    state, gone = ss.sign_out(state, "zomato.com", now=now)
    assert gone == ["zomato.com"] and state["cookies"] == [] and state["origins"] == [] and state["sites"] == {}
    # a browser that was open since before the sign-out closes now and saves what it had
    after = ss.merge(state, {"cookies": [cookie("sid", ".zomato.com"), cookie("ok", "maps.example")], "origins": []},
                     started_at=now - 10, now=now + 5)
    assert [c["domain"] for c in after["cookies"]] == ["maps.example"]
    # a browser started after the sign-out may sign in again
    again = ss.merge(after, {"cookies": [cookie("sid", ".zomato.com")], "origins": []}, started_at=now + 10,
                     signed_in="zomato.com", now=now + 20)
    assert "zomato.com" in again["sites"]


def test_sign_out_everywhere_drops_every_signed_in_site_only():
    now = time.time()
    state = ss.merge(ss.empty(), {"cookies": [cookie("a", ".swiggy.com"), cookie("b", ".lu.ma"), cookie("c", "news.example")],
                                  "origins": []}, started_at=now - 5, signed_in="swiggy.com", now=now)
    state["sites"]["lu.ma"] = {"saved_at": now}
    state, gone = ss.sign_out(state, "", now=now)
    assert sorted(gone) == ["lu.ma", "swiggy.com"] and [c["domain"] for c in state["cookies"]] == ["news.example"]


def test_site_names():
    assert [ss.site_of(u) for u in ("https://www.swiggy.com/x", "in.bookmyshow.com", "lu.ma", "shop.example.co.in")] == \
        ["swiggy.com", "bookmyshow.com", "lu.ma", "example.co.in"]


# ---------------------------------------------------------------- the browser manager


class Proc:
    def __init__(self):
        self.done = False

    def poll(self):
        return 0 if self.done else None


class Store:
    def __init__(self, state=None):
        self.state, self.saved, self.loaded = state or ss.empty(), [], []

    async def load(self, tenant_id):
        self.loaded.append(tenant_id)
        return self.state

    async def save(self, tenant_id, browser, started_at, signed_in=""):
        self.saved.append((tenant_id, browser, signed_in))


def manager(monkeypatch, store, **kw):
    started, sent, stopped = [], [], []

    def start(self, tenant_id=None, state=None):
        p = Proc()
        started.append((tenant_id, state))
        return p

    def exchange(self, proc, cmd):
        sent.append(cmd)
        if cmd["action"] == "saved_state":
            return {"state": {"cookies": [cookie("sid", ".swiggy.com")], "origins": []}}
        return {"url": cmd.get("url") or "https://www.swiggy.com/login", "ok": True}

    def stop(proc, grace_s=3.0):
        proc.done = True
        stopped.append(proc)
    monkeypatch.setattr(bs.BrowserSessions, "_start", start)
    monkeypatch.setattr(bs.BrowserSessions, "_exchange", exchange)
    monkeypatch.setattr(bs, "stop_worker", stop)
    return bs.BrowserSessions(store=store, **kw), started, sent, stopped


async def test_each_browser_starts_from_the_saved_sign_ins_and_saves_back_when_it_closes(monkeypatch):
    store = Store({**ss.empty(), "cookies": [cookie("sid", ".swiggy.com")]})
    b, started, sent, stopped = manager(monkeypatch, store)
    await b.step("chat", {"action": "navigate", "url": "https://www.swiggy.com/"}, tenant_id="t1")
    assert started == [("t1", store.state)]
    await b.close("chat")
    assert store.saved and store.saved[0][0] == "t1" and store.saved[0][1]["cookies"][0]["domain"] == ".swiggy.com"
    assert stopped


async def test_while_the_person_signs_in_the_agent_is_kept_off_and_the_browser_stays_open(monkeypatch):
    b, started, sent, stopped = manager(monkeypatch, Store(), idle_s=1, spare_after_s=1)
    await b.step("chat", {"action": "navigate", "url": "https://www.swiggy.com/login"}, tenant_id="t1")
    b.hold("chat", 600)
    out = await b.step("chat", {"action": "read"}, tenant_id="t1")
    assert "signing in" in out["error"]
    assert (await b.step("chat", {"action": "person_shot"}, by_person=True)).get("ok")
    proc, _ = b._procs["chat"]
    b._procs["chat"] = (proc, time.monotonic() - 100)          # untouched for a while, but held: not closed
    await b._reap()
    assert b.alive("chat") and not stopped
    b.release("chat")                                          # done: now an idle browser closes as usual, saving first
    await b._reap()
    assert not b.alive("chat") and stopped


async def test_the_agent_can_never_send_the_persons_own_actions(monkeypatch):
    b, *_ = manager(monkeypatch, Store())
    await b.step("chat", {"action": "navigate", "url": "https://www.swiggy.com/login"}, tenant_id="t1")
    for action in bs.PERSON_ACTIONS:
        assert (await b.step("chat", {"action": action, "text": "x"}, tenant_id="t1")).get("error") == "unknown action"


async def test_signing_out_clears_that_site_in_every_open_browser_of_that_person_only(monkeypatch):
    b, started, sent, stopped = manager(monkeypatch, Store())
    await b.step("mine", {"action": "navigate", "url": "https://a.example/"}, tenant_id="t1")
    await b.step("theirs", {"action": "navigate", "url": "https://b.example/"}, tenant_id="t2")
    sent.clear()
    await b.forget("t1", ["swiggy.com"])
    assert sent == [{"action": "forget_site", "site": "swiggy.com"}]


# ---------------------------------------------------------------- chat commands


async def test_signed_in_sites_and_sign_out_from_the_chat():
    now = time.time()
    state = ss.merge(ss.empty(), {"cookies": [cookie("sid", ".swiggy.com")], "origins": []}, started_at=now, signed_in="swiggy.com")
    forgotten = []

    class S:
        async def sites(self, tid):
            return state["sites"]

        async def sign_out(self, tid, site=""):
            nonlocal state
            state, gone = ss.sign_out(state, site)
            return gone

    async def forget(tid, sites):
        forgotten.extend(sites)
    app = SimpleNamespace(state=SimpleNamespace(browsers=SimpleNamespace(server=SimpleNamespace(store=S(), forget=forget))))
    listed = await signin_link.command(app, "t1", "signed-in sites")
    assert "swiggy.com" in listed and "30 days left" in listed
    assert "Signed out of swiggy.com" in await signin_link.command(app, "t1", "sign out of Swiggy")
    assert forgotten == ["swiggy.com"]
    assert "not signed in to any" in await signin_link.command(app, "t1", "my logins")
    assert await signin_link.command(app, "t1", "sign out of my account please") is None
    assert await signin_link.command(app, "t1", "what is the weather") is None


async def test_the_browser_guard_follows_names_to_where_they_point(monkeypatch):
    """A name that points into a private network (localtest.me, 169.254.169.254.nip.io) is blocked like the address itself."""
    import asyncio
    from src.box import guard
    guard._RESOLVED.clear()
    answers = {"metadata.example": "169.254.169.254", "loop.example": "127.0.0.1", "shop.example": "93.184.216.34"}

    async def fake_getaddrinfo(host, port):
        if host not in answers:
            raise OSError("no such name")
        return [(None, None, None, None, (answers[host], port))]
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", fake_getaddrinfo)
    assert await guard.resolves_private("metadata.example") and await guard.resolves_private("loop.example")
    assert await guard.resolves_private("169.254.169.254") and await guard.resolves_private("localhost")
    assert not await guard.resolves_private("shop.example") and not await guard.resolves_private("8.8.8.8")
    assert not await guard.resolves_private("unknown.example")       # the browser reports an unknown name itself


async def test_a_sign_in_link_left_unused_stops_holding_the_browser_when_it_runs_out(monkeypatch):
    """The browser was held past the link's end: step looked only at whether a hold existed, not at its end time."""
    b, *_ = manager(monkeypatch, Store())
    await b.step("chat", {"action": "navigate", "url": "https://lu.ma/signin"}, tenant_id="t1")
    b.hold("chat", 600)
    assert "signing in" in (await b.step("chat", {"action": "read"}, tenant_id="t1")).get("error", "")
    b._held["chat"] = time.monotonic() - 1                     # the link's time is over
    assert "signing in" not in (await b.step("chat", {"action": "read"}, tenant_id="t1")).get("error", "")
