"""Windows download: the page links the current installer publicly; chat answers with its address."""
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
    for r in (legal.router, updates_router):
        app.include_router(r)
    app.state.settings = SimpleNamespace(desktop_releases_dir=str(tmp_path), public_base_url="https://ai.example.com/smara", **settings)
    app.state.pool = NoRows()
    if release:
        (tmp_path / release["file"]).write_bytes(b"MZ installer")
        (tmp_path / "latest.json").write_text(json.dumps(release))
    return TestClient(app)


def test_the_words_that_ask_for_the_app():
    for word in ("desktop", "download desktop", "windows app"):
        assert desktop_download.is_command(word)
    for word in ("desktop approvals", "stop desktop approvals", "how do I use the desktop", ""):
        assert not desktop_download.is_command(word)


def test_the_public_page_offers_the_download_and_says_signing_in_is_what_is_private(tmp_path):
    page = client(tmp_path, smara_wa_number="919000000001").get("/windows").text
    for must in ("Windows only", "beta", "WhatsApp or Telegram", 'href="desktop/windows"', "Download for Windows", "not signed", "More info", "Run anyway",
                 "in your own chat", "Open WhatsApp", "Tap <strong>Yes</strong>"):
        assert must in page, must
    assert "invite-only" not in page and "?t=" not in page and "Smara Desktop_0.2.7" not in page


def test_the_page_says_so_when_there_is_no_release_yet(tmp_path):
    page = client(tmp_path, release=None).get("/windows").text
    assert "not ready to download yet" in page and "Download for Windows" not in page


def test_the_public_download_is_always_the_current_installer(tmp_path):
    c = client(tmp_path)
    got = c.get("/desktop/windows")
    assert got.status_code == 200 and got.content == b"MZ installer" and "0.2.7_x64-setup.exe" in got.headers["content-disposition"]
    assert client(tmp_path / "none", release=None).get("/desktop/windows").status_code == 404


def test_the_chat_command_gives_the_public_page_and_the_sign_in_steps(tmp_path):
    import asyncio
    app = client(tmp_path).app
    reply = asyncio.run(desktop_download.reply_for(app, "any-tenant"))
    assert "https://ai.example.com/smara/windows" in reply and "Sign in" in reply and "tap Yes" in reply and "?t=" not in reply
    assert "not ready" in asyncio.run(desktop_download.reply_for(client(tmp_path / "x", release=None).app, "t"))


def test_the_home_page_points_to_that_page_and_not_to_a_file(tmp_path):
    page = client(tmp_path).get("/").text
    assert 'href="/smara/windows"' in page and ".exe" not in page and "desktop/download" not in page


def test_the_update_feed_and_download_listing_never_show_the_folder(tmp_path):
    c = client(tmp_path)
    assert c.get("/desktop/download/").status_code in (404, 405) and c.get("/desktop/download").status_code in (404, 405)
    assert c.get("/desktop/download/..%2Flatest.json").status_code == 404
    assert c.get("/desktop/download/latest.json").status_code == 404
    feed = c.get("/desktop/update/windows/x86_64/0.0.1").json()
    assert set(feed) <= {"version", "notes", "pub_date", "url", "signature"}


def test_the_one_line_install_script_names_the_current_installer_and_its_fingerprint(tmp_path):
    import hashlib
    c = client(tmp_path)
    got = c.get("/desktop/install.ps1")
    assert got.status_code == 200 and got.headers["content-type"].startswith("text/plain")
    body = got.text
    assert "$sha256 = '" + hashlib.sha256(b"MZ installer").hexdigest() + "'" in body
    assert "$url = 'https://ai.example.com/smara/desktop/windows'" in body and "0.2.7" in body
    assert "Get-FileHash" in body and "throw" in body and "SMARA_INSTALL_CHECK_ONLY" in body
    assert "{base}" not in body and "{sha}" not in body and "{version}" not in body
    assert client(tmp_path / "none", release=None).get("/desktop/install.ps1").status_code == 404


def test_the_fingerprint_follows_a_replaced_installer(tmp_path):
    c = client(tmp_path)
    first = c.get("/desktop/install.ps1").text
    (tmp_path / RELEASE["file"]).write_bytes(b"MZ a newer installer")
    assert c.get("/desktop/install.ps1").text != first


def test_the_page_shows_the_one_line_with_the_real_address(tmp_path):
    page = client(tmp_path).get("/windows").text
    assert "irm https://ai.example.com/smara/desktop/install.ps1 | iex" in page and 'href="desktop/install.ps1"' in page
    assert "Download for Windows" in page and "login ABCD-EFGH" in page
    assert page.index("apps.microsoft.com/detail/9NB88VLQKHGL") < page.index("irm https://")          # the Store comes first


def test_the_chat_word_gives_the_store_link_first_then_the_page(tmp_path):
    import asyncio
    from src import identity
    reply = asyncio.run(desktop_download.reply_for(client(tmp_path).app, "t"))
    assert identity.STORE_URL in reply and "https://ai.example.com/smara/windows" in reply
    assert reply.index(identity.STORE_URL) < reply.index("/windows")
