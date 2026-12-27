"""Who the person is (role and one line), the search API order and the numbers by role. No database here: see
test_person_role_db.py for the saved role, the tool, the follow-up and the operator summary. All names are made up."""
import asyncio
import json

import httpx
import pytest

from src import prefs
from src.agent import tools, web
from src.agent.policy import SessionCtx, pre_tool_use


def test_every_brief_is_for_a_known_role():
    assert set(prefs.BRIEFS) <= set(prefs.ROLES) and "other" in prefs.ROLES
    assert all(prefs.ROLES[r] for r in prefs.ROLES)


def test_who_line_says_whether_the_role_was_confirmed():
    assert prefs.who_line(dict(prefs.DEFAULT)) == ""
    guess = prefs.who_line({"role": "student", "about": "second year BCom", "role_confirmed": False})
    assert "studying" in guess and "second year BCom" in guess and "not confirmed" in guess
    assert "agreed" in prefs.who_line({"role": "ca", "about": "", "role_confirmed": True})


def test_the_instructions_ask_for_the_role_until_it_is_known_and_then_use_it():
    unknown = prefs.prompt_block(dict(prefs.DEFAULT))
    assert "not known yet" in unknown and "set_about_person" in unknown
    known = prefs.prompt_block({**prefs.DEFAULT, "role": "job_seeker", "about": "data analyst roles in Pune"})
    assert "looking for a job" in known and "data analyst roles in Pune" in known and "not known yet" not in known


def test_the_tool_exists_for_every_kind_of_run_and_only_the_owners_own_words_may_use_it():
    names = {t["function"]["name"] for t in tools.TOOLS}
    assert "set_about_person" in names and "set_about_person" in {t["function"]["name"] for t in tools.CORE_TOOLS}
    known = frozenset(names)
    for trust, denied in (("TRUSTED", False), ("UNTRUSTED", True), ("SYSTEM", True)):
        d = pre_tool_use(SessionCtx(id="s", tenant_id="t", trust=trust), "set_about_person", {"role": "student"}, known)
        assert (d.verdict == "deny") is denied, (trust, d)


def test_a_brief_never_goes_out_without_the_person_saying_yes():
    """The offer is made in words to the model; Smara sets the repeating task up only after a yes. Nothing in the code sends it."""
    for role in prefs.BRIEFS:
        offer = prefs.brief_offer(role)
        assert "Only if they say yes" in offer and "schedule_followup" in offer and prefs.BRIEFS[role] in offer
    assert "weekly" in prefs.brief_offer("ca") and "daily" in prefs.brief_offer("student")
    assert "24 hours" in prefs.brief_offer("student")             # honest about WhatsApp: it waits if they have been away


# ---------------------------------------------------------------- search APIs
def tavily_client(rows, seen):
    def handler(request):
        seen.append((str(request.url), request.headers.get("authorization"), request.content))
        return httpx.Response(200, json={"results": rows})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_tavily_results_become_the_same_list_the_agent_already_reads():
    seen = []
    rows = [{"title": "LIC Jeevan Utsav", "url": "https://licindia.example/p/871", "content": "Plan 871 details " * 40},
            {"title": "No link", "url": "", "content": "x"}, {"title": "Odd", "url": "ftp://x", "content": "y"}]
    out = asyncio.run(web.tavily_search("tvly-test", "lic plan 871", client=tavily_client(rows, seen)))
    assert out == [{"title": "LIC Jeevan Utsav", "url": "https://licindia.example/p/871", "snippet": ("Plan 871 details " * 40)[:300]}]
    url, auth, body = seen[0]
    assert url == "https://api.tavily.com/search" and auth == "Bearer tvly-test" and b"lic plan 871" in body


def test_tavily_brings_the_text_of_the_top_pages_so_a_fact_needs_no_browser():
    seen = []
    page = "Darshan timings: 4:30 AM to 1 PM and 4 PM to 8:45 PM. Sandhya aarti at 6:30 PM. " * 60
    rows = [{"title": f"Page {i}", "url": f"https://site{i}.example/t", "content": "short", "raw_content": page} for i in range(6)]
    rows[1]["raw_content"] = "too short to be a page"
    out = asyncio.run(web.tavily_search("tvly-test", "temple evening timings", client=tavily_client(rows, seen)))
    assert json.loads(seen[0][2])["include_raw_content"] == "markdown"
    assert [("text" in r) for r in out] == [True, False, True, True, False, False]        # the top 4 that have a real page
    assert len(out[0]["text"]) == web.PAGE_TEXT_CHARS + 1 and out[0]["text"].endswith("…") and "\n" not in out[0]["text"]


def test_with_page_text_the_agent_is_told_to_answer_from_it_and_the_helper_sees_it(monkeypatch):
    with_text = [{"title": "A", "url": "https://a.example", "snippet": "s", "text": "Opens at 4 PM. " * 20}]
    out, _ = search_with(monkeypatch, tavily="k", tavily_rows=with_text)
    assert out["next"] == web.WITH_TEXT
    out, _ = search_with(monkeypatch, tavily="k", tavily_rows=ROW)
    assert "browser_step navigate" in out["next"]
    from src.agent import browse

    async def search(app, ctx, args):
        return {"results": with_text}
    monkeypatch.setattr(web, "web_search", search)
    helper = browse.Job.__new__(browse.Job)
    helper.steps, helper.app = [], None
    helper.ctx = lambda: None
    seen = asyncio.run(helper.search({"query": "q"}))
    assert "page text: Opens at 4 PM." in seen


class App:
    class state:
        settings = type("S", (), {})()
        browsers = None
        pool = None


def search_with(monkeypatch, tavily="", brave="", tavily_rows=None, brave_rows=None, tavily_error=False):
    calls = []

    async def fake_tavily(key, query, client=None):
        calls.append("tavily")
        if tavily_error:
            raise httpx.ConnectError("down")
        return tavily_rows or []

    async def fake_brave(key, query, client=None):
        calls.append("brave")
        return brave_rows or []
    monkeypatch.setattr(web, "tavily_search", fake_tavily)
    monkeypatch.setattr(web, "api_search", fake_brave)

    class Browsers:
        async def step(self, *a, **k):
            calls.append("browser")
            return {"error": "no browser in this test"}

        async def close(self, sid):
            pass
    app = App()
    app.state = type("St", (), {"settings": type("S", (), {"tavily_api_key": tavily, "brave_search_api_key": brave,
                                                           "public_base_url": ""})(), "browsers": Browsers(), "pool": None})()
    out = asyncio.run(web.web_search(app, SessionCtx(id="s", tenant_id="t", trust="TRUSTED"), {"query": "lic plan 871"}))
    return out, calls


ROW = [{"title": "A", "url": "https://a.example", "snippet": "s"}]


def test_tavily_is_tried_first_and_the_others_are_not_asked_when_it_answers(monkeypatch):
    out, calls = search_with(monkeypatch, tavily="k", brave="b", tavily_rows=ROW, brave_rows=ROW)
    assert out["engine"] == "tavily-api" and calls == ["tavily"]


def test_brave_answers_when_tavily_fails_or_finds_nothing(monkeypatch):
    out, calls = search_with(monkeypatch, tavily="k", brave="b", tavily_error=True, brave_rows=ROW)
    assert out["engine"] == "brave-api" and calls == ["tavily", "brave"]
    out, calls = search_with(monkeypatch, tavily="k", brave="b", tavily_rows=[], brave_rows=ROW)
    assert out["engine"] == "brave-api" and calls == ["tavily", "brave"]


def test_with_no_key_nothing_calls_a_search_api(monkeypatch):
    out, calls = search_with(monkeypatch)
    assert "tavily" not in calls and "brave" not in calls


def test_the_key_is_read_from_the_environment(monkeypatch):
    from src.config import load_settings
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-x")
    assert load_settings().tavily_api_key == "tvly-x"
    monkeypatch.delenv("TAVILY_API_KEY")
    assert load_settings().tavily_api_key == ""


# ---------------------------------------------------------------- cost
def test_the_cost_of_a_call_counts_cached_input_at_its_own_price():
    from src import ops_summary
    assert (ops_summary.PRICE_IN, ops_summary.PRICE_CACHED, ops_summary.PRICE_OUT) == (126.0, 20.0, 390.0)
    # 1M prompt tokens of which 0.9M cached, 0.1M output: 0.1*126 + 0.9*20 + 0.1*390
    rupees = 100000 * ops_summary.PRICE_IN / 1e6 + 900000 * ops_summary.PRICE_CACHED / 1e6 + 100000 * ops_summary.PRICE_OUT / 1e6
    assert round(rupees, 2) == 69.6
