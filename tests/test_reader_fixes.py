"""13 Dec 2026, real Desktop chats: every web search failed as "Tool failed: ValueError" (the model asked for 10 results), cinema
pages over 1 MB failed outright, a page that fills itself in with JavaScript said only "ValueError", and Google Calendar links were
reported as failed (net::ERR_ABORTED) though the tab opened them. Fixture HTTP only; no live site is contacted."""
import asyncio
from types import SimpleNamespace

import httpx
import pytest

from smara import managed_browser
from smara.native_tools import READER_AGENT, NativeTools


def call(tools, name, **kwargs):
    return asyncio.run(tools.call(name, kwargs))


def _pdf(text: str) -> bytes:
    """A one-page PDF with real text in it."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def test_any_result_count_is_taken(tmp_path, monkeypatch):
    seen = []

    async def search(query, count, client=None):
        seen.append(count)
        return {"results": []}
    monkeypatch.setattr("smara.native_search.web_search", search)
    tools = NativeTools(tmp_path)
    for n in (10, 99, 0, 3):
        call(tools, "web_search", query=f"PVR {n}", max_results=n)
    assert seen == [8, 8, 5, 3]
    with pytest.raises(ValueError, match="max_results must be a whole number"):    # says which argument, not just "ValueError"
        call(tools, "web_search", query="PVR", max_results="ten")
    from smara.native_tools import reader_error
    try:
        call(tools, "web_search", query="PVR", limit=3)
    except ValueError as exc:
        assert "does not take limit" in reader_error(exc)


def test_a_public_pdf_is_read_here_and_says_who_reads(tmp_path, monkeypatch):
    monkeypatch.setattr("smara.research._is_public_http_url", lambda url: True)
    agents = []

    def reply(request):
        agents.append(request.headers["user-agent"])
        return httpx.Response(200, content=_pdf("KIA-8 Airport to Electronic City stage fare Rs 360 for this route"),
                              headers={"content-type": "application/pdf"})
    client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    out = call(NativeTools(tmp_path, client), "fetch_url", url="https://transport.example/fares.pdf")
    assert "Rs 360" in out["text"] and "[page 1]" in out["text"]
    assert agents == [READER_AGENT] and "+https://" in READER_AGENT
    asyncio.run(client.aclose())


def test_a_page_with_no_text_without_javascript_says_to_use_the_browser(tmp_path, monkeypatch):
    monkeypatch.setattr("smara.research._is_public_http_url", lambda url: True)
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(
        200, text="<html><body><div id='root'></div><script>app()</script></body></html>", headers={"content-type": "text/html"})))
    with pytest.raises(ValueError, match="browser_open"):
        call(NativeTools(tmp_path, client), "fetch_url", url="https://shows.example/movie")
    asyncio.run(client.aclose())


class _Page:
    def __init__(self, lands_on):
        self.url, self.lands_on = "about:blank", lands_on

    async def goto(self, url, **kw):
        self.url = self.lands_on
        raise RuntimeError(f"Page.goto: net::ERR_ABORTED at {url}")

    async def wait_for_load_state(self, *a, **kw):
        return None


def _browser(page, monkeypatch):
    b = managed_browser.ManagedBrowser.__new__(managed_browser.ManagedBrowser)
    b.sessions = {"s": SimpleNamespace(pages={"t": page}, active_tab="t", generation=0)}

    async def nothing(*a, **kw):
        return None

    async def observe(sid):
        return {"url": page.url}
    monkeypatch.setattr(managed_browser.mb, "settle", nothing)
    b._save_logins, b._observe = nothing, observe
    return b


def test_a_site_that_moves_itself_while_loading_is_read_where_it_landed(monkeypatch):
    page = _Page("https://calendar.google.com/calendar/u/0/r/month")
    out = asyncio.run(_browser(page, monkeypatch)._navigate("s", "https://calendar.google.com/calendar/u/0/r/month"))
    assert out["url"].startswith("https://calendar.google.com/")


def test_an_aborted_open_that_left_the_site_still_fails(monkeypatch):
    page = _Page("https://accounts.example.com/login")
    with pytest.raises(RuntimeError, match="ERR_ABORTED"):
        asyncio.run(_browser(page, monkeypatch)._navigate("s", "https://calendar.google.com/calendar/u/0/r/month"))
