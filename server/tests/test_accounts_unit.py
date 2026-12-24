"""Connect Google and sign-in by code, the parts that need no database."""
import time
from types import SimpleNamespace

from src.accounts import google
from src.agent import policy
from src.box import browser_codes
from src.box import saved_sites as ss


def test_codes_are_recognised_and_words_are_not():
    for said in ("482913", "OTP is 4829", "code: 48291374", "A1B2C3", " 123456 "):
        assert browser_codes.CODE.match(said), said
    for said in ("thanks", "ok done", "123", "call me at 9876543210 please", "kal 5 baje"):
        assert not browser_codes.CODE.match(said), said


def test_access_needs_every_scope_of_it():
    assert google.access_of(google.ACCESS["calendar"]) == ["calendar"]
    assert google.access_of(google.ACCESS["gmail"][:1]) == []            # read-only Gmail is not "gmail" (it also writes)
    assert set(google.access_of(google.ACCESS["calendar"] + google.ACCESS["gmail"])) == {"calendar", "gmail"}


def test_event_times_are_india_time_or_all_day():
    assert google._when("2026-12-14T11:00") == {"dateTime": "2026-12-14T11:00:00", "timeZone": "Asia/Kolkata"}
    assert google._when("2026-12-14") == {"date": "2026-12-14"}
    assert google._when("2026-12-14T11:00:00+05:30")["dateTime"].endswith("+05:30")


def test_an_email_reply_keeps_the_thread_and_html_is_read_as_text():
    import base64
    raw = base64.urlsafe_b64decode(google._raw("a@b.in", "Re: Hi", "Thanks!", {"message_id": "<x@y>", "references": ""}))
    assert b"In-Reply-To: <x@y>" in raw and b"To: a@b.in" in raw
    assert google._strip_html("<p>Hello&nbsp;there</p><script>evil()</script>") == "Hello\xa0there"


def test_accounts_are_only_for_the_persons_own_chat_and_sending_mail_waits_for_a_tap():
    known = frozenset({"gmail", "google_calendar", "connect_account", "ask_for_code"})
    owner = policy.SessionCtx(id="s", tenant_id="t", trust="TRUSTED")
    for trust in ("SYSTEM", "UNTRUSTED"):
        ctx = policy.SessionCtx(id="s", tenant_id="t", trust=trust)
        for name in known:
            assert policy.pre_tool_use(ctx, name, {"action": "list"}, known).verdict == "deny", (trust, name)
    assert policy.pre_tool_use(owner, "gmail", {"action": "search"}, known).verdict == "allow"
    assert policy.pre_tool_use(owner, "google_calendar", {"action": "create"}, known).verdict == "allow"
    send = policy.pre_tool_use(owner, "gmail", {"action": "send", "to": "ca@firm.in", "subject": "GST", "body": "Hi"}, known)
    assert send.verdict == "approve" and "ca@firm.in" in send.card and "Hi" in send.card
    assert policy.pre_tool_use(owner, "google_calendar", {"action": "delete", "event_id": "abc"}, known).verdict == "approve"


def test_a_site_used_again_keeps_its_sign_in_longer():
    day = 86400
    saved = {**ss.empty(), "sites": {"zomato.com": {"saved_at": time.time() - 20 * day}}}
    browser = {"cookies": [{"name": "s", "domain": ".zomato.com", "path": "/", "value": "v"}], "origins": []}
    out = ss.merge(saved, browser, started_at=time.time() - 60)
    assert out["sites"]["zomato.com"]["saved_at"] > time.time() - 60


async def test_a_code_reply_goes_into_the_page_and_never_to_the_agent(monkeypatch):
    typed, later = [], []

    class Server:
        def alive(self, sid):
            return True

        async def step(self, sid, args, tenant_id=None, by_person=False, **kw):
            assert by_person
            typed.append((sid, args))
            return {"ok": True}
    app = SimpleNamespace(state=SimpleNamespace(browsers=SimpleNamespace(server=Server())))
    import src.box.signin_link as sl
    monkeypatch.setattr(sl, "_later", lambda app, coro: (later.append(coro), coro.close()))
    assert await browser_codes.capture(app, "t1", "482913") is None                  # nothing was asked: an ordinary message
    browser_codes._asks(app)["t1"] = {"sid": "chat-9", "site": "zomato.com", "at": time.time()}
    reply = await browser_codes.capture(app, "t1", "482913")
    assert reply and "482913" not in reply and typed == [("chat-9", {"action": "person_type", "text": "482913"})]
    assert later and "t1" not in browser_codes._asks(app)                          # used once
    assert await browser_codes.capture(app, "t1", "482913") is None


async def test_chat_commands_without_a_connection():
    async def nothing(pool, tenant_id):
        return None
    google.saved, real = nothing, google.saved
    try:
        app = SimpleNamespace(state=SimpleNamespace(pool=None))
        assert "No accounts" in await google.command(app, "t", "connected accounts")
        assert "not connected" in await google.command(app, "t", "disconnect google")
        assert await google.command(app, "t", "what's on my calendar") is None
    finally:
        google.saved = real
