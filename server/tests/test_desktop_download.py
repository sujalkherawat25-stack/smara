"""Invite-only Windows download: the public page is honest and links no installer; bad links are refused plainly."""
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src import desktop_download
from src.desktop_updates import router as updates_router
from src.ingest import legal

RELEASE = {"version": "0.2.7", "file": "Smara Desktop_0.2.7_x64-setup.exe", "signature": "c2ln", "notes": "Fixes"}


class NoRows:
    """A pool whose database never has the link: every lookup and update finds nothing."""
    @asynccontextmanager
    async def connection(self):
        class Conn:
            async def execute(self, *a, **k):
                class R:
                    async def fetchone(self):
                        return None
                return R()
        yield Conn()


def client(tmp_path, release=RELEASE, **settings):
    app = FastAPI()
    for r in (desktop_download.router, legal.router, updates_router):
        app.include_router(r)
    app.state.settings = SimpleNamespace(desktop_releases_dir=str(tmp_path), public_base_url="https://ai.example.com/smara", **settings)
    app.state.pool = NoRows()
    if release:
        (tmp_path / release["file"]).write_bytes(b"MZ installer")
        (tmp_path / "latest.json").write_text(json.dumps(release))
    desktop_download._bad.clear()
    return TestClient(app)


def test_the_words_that_ask_for_the_app():
    for word in ("desktop", "download desktop", "windows app"):
        assert desktop_download.is_command(word)
    for word in ("desktop approvals", "stop desktop approvals", "how do I use the desktop", ""):
        assert not desktop_download.is_command(word)


def test_the_public_page_says_windows_only_invite_only_unsigned_and_links_no_installer(tmp_path):
    page = client(tmp_path, smara_wa_number="919000000001").get("/windows").text
    for must in ("Windows only", "invite-only", "WhatsApp or Telegram", "send <strong>desktop</strong>", "not signed", "More info", "Run anyway",
                 "confirming in your own chat"):
        assert must in page, must
    assert ".exe" not in page and "/desktop/download" not in page and "/desktop/get" not in page and "?t=" not in page


def test_the_home_page_points_to_that_page_and_not_to_a_file(tmp_path):
    page = client(tmp_path).get("/").text
    assert 'href="/smara/windows"' in page and ".exe" not in page and "desktop/download" not in page


def test_an_unknown_link_gets_one_plain_page_whether_it_looks_real_or_not(tmp_path):
    c = client(tmp_path)
    for url in ("/desktop/get", "/desktop/get?t=", "/desktop/get?t=nonsense", "/desktop/get?t=" + "x" * 500):
        got = c.get(url)
        assert got.status_code == 404 and "does not work" in got.text and "Smara Desktop_0.2.7" not in got.text
    posted = c.post("/desktop/get", content=b"t=nonsense", headers={"content-type": "application/x-www-form-urlencoded"})
    assert posted.status_code == 404 and posted.content != b"MZ installer"
    assert c.post("/desktop/get").status_code == 404


def test_guessing_is_walled_off_after_a_burst_of_wrong_links(tmp_path):
    c = client(tmp_path)
    codes = [c.get(f"/desktop/get?t=guess{i}").status_code for i in range(desktop_download.MAX_BAD_PER_MINUTE + 3)]
    assert codes[0] == 404 and codes[-1] == 429


def test_nothing_to_give_when_no_release_is_published(tmp_path):
    c = client(tmp_path, release=None)
    assert c.post("/desktop/get", content=b"t=x", headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 503


def test_the_update_feed_and_download_listing_never_show_the_folder(tmp_path):
    c = client(tmp_path)
    assert c.get("/desktop/download/").status_code in (404, 405) and c.get("/desktop/download").status_code in (404, 405)
    assert c.get("/desktop/download/..%2Flatest.json").status_code == 404
    assert c.get("/desktop/download/latest.json").status_code == 404
    feed = c.get("/desktop/update/windows/x86_64/0.0.1").json()
    assert set(feed) <= {"version", "notes", "pub_date", "url", "signature"}


def test_the_hash_is_not_the_token():
    assert desktop_download._hash("abc") != "abc" and len(desktop_download._hash("abc")) == 64
