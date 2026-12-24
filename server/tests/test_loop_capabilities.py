"""The agent loop's handling of real trouble seen on 10 Dec 2026: a batch of lookups refused before any ran, a document bounced three
times for citations, an empty make_document call, one dead site timing out six times, two replies to two messages a second apart, and
progress notes that said 'worked on the website' about every site."""
import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from src import agent_loop as al
from src.agent import documents
from src.box import browser_session as bs


def call(i, name):
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": "{}"}}


def test_a_batch_of_lookups_is_judged_by_the_jobs_that_ran_not_the_calls_made():
    asked = [{"role": "system", "content": "s"}, {"role": "user", "content": "audit programme for a pharma company"}]
    batch = {"role": "assistant", "content": "", "tool_calls": [call(i, "browse") for i in range(1, 5)]}
    assert al.enough_lookups(asked + [batch]) is None                       # none has run: the first of four goes ahead
    done = [{"role": "tool", "tool_call_id": f"c{i}", "content": "{}"} for i in range(1, 4)]
    assert al.enough_lookups(asked + [batch] + done) is not None            # three ran: the fourth is the one turned back
    err = al.enough_lookups(asked + [batch] + done)["error"]
    assert err.startswith("3 web lookups ran") and "Answer now" in err
    # a refused call does not count as a job that ran
    refused = done[:2] + [{"role": "tool", "tool_call_id": "c3", "content": json.dumps({"error": "3 web lookups already ran"})}]
    assert al.enough_lookups(asked + [batch] + refused) is None


def test_make_document_takes_the_call_as_it_was_meant():
    # no kind, blocks cut into pieces at their commas out of one JSON list (the real call)
    cut = ['[{"type": "paragraph"', ' "text": "Company: Acme Ltd"}', ' {"type": "heading"', ' "text": "A. Planning"}]']
    a = documents.tidy_args({"title": "Audit programme", "blocks": cut})
    assert a["kind"] == "custom" and [b["type"] for b in a["blocks"]] == ["paragraph", "heading"]
    # plain sentences become paragraphs; a JSON text is read; a block with words but no type is a paragraph; columns+rows a table
    assert documents.tidy_args({"blocks": ["One.", "Two."]})["blocks"] == [{"type": "paragraph", "text": "One."}, {"type": "paragraph", "text": "Two."}]
    assert documents.tidy_args({"kind": "custom", "blocks": '[{"type": "note", "text": "x"}]'})["blocks"][0]["type"] == "note"
    t = documents.tidy_args({"blocks": [{"text": "hello"}, {"columns": ["A"], "rows": [["1"]]}]})["blocks"]
    assert t[0]["type"] == "paragraph" and t[1]["type"] == "table"
    assert documents.tidy_args({"kind": "statement", "party_id": "x"}) == {"kind": "statement", "party_id": "x"}   # other kinds untouched
    assert documents.clean_custom(documents.tidy_args({"blocks": ["Hello there."]}))[0]["text"] == "Hello there."


def test_progress_notes_name_the_site_or_the_question():
    act = {"now": "browser_step", "detail": al._detail("browser_step", {"action": "navigate", "url": "https://www.ca2013.com/section-188/"}), "done": ["web_search"]}
    assert act["detail"] == "ca2013.com"
    assert "ca2013.com" in al.progress_text(act, "english", 0)
    goal = al._detail("web_search", {"query": "Due dates for filing Form MSME-1 half-yearly return under the Specified Companies rules"})
    assert goal == "Due dates for filing Form MSME-1 half-yearly…"     # cut, and marked as cut
    assert al._detail("browse", {"goal": "Today is Monday 21 December 2026. Get the fares"}) == ""   # an order to the web helper, not for them
    assert al._detail("browser_step", {"action": "click", "ref": 3}) == "" and al._detail("browser_step", None) == ""
    assert "ca2013" not in al.progress_text({"now": "browser_step", "done": []}, "english", 0)      # no detail: as before


async def test_a_site_that_timed_out_is_not_tried_again_for_ten_minutes(monkeypatch):
    sessions = bs.BrowserSessions(max_sessions=2, step_timeout_s=0.2)
    calls = []

    class Proc:
        def poll(self):
            return None

    sessions._procs["s1"] = (Proc(), time.monotonic())

    def exchange(proc, cmd):
        calls.append(cmd.get("url"))
        time.sleep(0.5)                                              # slower than the step limit
        return {"url": cmd.get("url")}
    monkeypatch.setattr(sessions, "_exchange", exchange)
    monkeypatch.setattr(bs, "stop_worker", lambda *a, **k: None)
    first = await sessions.step("s1", {"action": "navigate", "url": "https://www.slow.example/a"})
    assert "timed out" in first["error"]
    sessions._procs["s1"] = (Proc(), time.monotonic())               # a fresh browser, as the next step would start
    second = await sessions.step("s1", {"action": "navigate", "url": "https://slow.example/b"})
    assert "did not answer a moment ago" in second["error"] and calls == ["https://www.slow.example/a"]   # no second 100 s wait
    other = await sessions.step("s1", {"action": "navigate", "url": "https://fine.example/"})
    assert "timed out" in other["error"] and calls[-1] == "https://fine.example/"                         # another site is still tried
    assert await sessions.step("other-chat", {"action": "text"}) != second                                 # and it is per chat


async def test_two_messages_a_second_apart_start_one_run_and_the_second_joins_it(monkeypatch):
    from src.ingest import owner_flow
    started, attached, live = [], [], []

    async def attach(app, tenant_id, content, files=()):
        if live:
            attached.append(content)
            return True
        return False

    async def start(app, **kw):
        await asyncio.sleep(0.05)                                    # the run is marked live only after its instructions are built
        started.append(kw["content"])
        live.append(1)

    async def by_id(pool, tid):
        return SimpleNamespace(id=tid)
    monkeypatch.setattr(owner_flow, "attach_to_running", attach)
    monkeypatch.setattr(owner_flow, "start_session", start)
    import src.tenants as tenants
    monkeypatch.setattr(tenants, "by_id", by_id)
    app = SimpleNamespace(state=SimpleNamespace(pool=None, settings=SimpleNamespace(owner_files_dir="x"), agent_background=True))
    msg = lambda text: SimpleNamespace(text=text, media_id=None, file_refs=(), kind="text", caption=None, channel="whatsapp", wamid="w")
    await asyncio.gather(owner_flow._agent(app, "t1", msg("forwarded booking")), owner_flow._agent(app, "t1", msg("is it direct?")))
    assert started == ["forwarded booking"] and attached == ["is it direct?"]
    started.clear(); attached.clear(); live.clear()
    await asyncio.gather(owner_flow._agent(app, "t1", msg("a")), owner_flow._agent(app, "t2", msg("b")))   # different people do not wait
    assert sorted(started) == ["a", "b"]
