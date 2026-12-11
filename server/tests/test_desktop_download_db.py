"""Invite-only Windows download against the real database: links are hashed, expire, run out, and are asked for in chat."""
import json
from dataclasses import replace
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi import FastAPI
from test_agent_db import env, one, owner  # noqa: F401,F811

from src import desktop_download
from src.desktop_updates import router as updates_router
from src.ingest.dispatch import dispatch

RELEASE = {"version": "0.2.7", "file": "Smara Desktop_0.2.7_x64-setup.exe", "signature": "c2ln", "notes": "Fixes"}
FORM = {"content-type": "application/x-www-form-urlencoded"}
_ids = iter(range(1, 1000))


def set_up(env, tmp_path, release=RELEASE, beta="*"):
    """The shared test app, pointed at a temp releases folder; `beta` is who may use Desktop ('*' = everyone, '' = nobody)."""
    env.app.state.settings = replace(env.app.state.settings, desktop_releases_dir=str(tmp_path),
                                     public_base_url="https://smara.test/smara", pc_browser_tenants=beta)
    for f in tmp_path.glob("*"):
        f.unlink()
    if release:
        (tmp_path / release["file"]).write_bytes(b"MZ installer")
        (tmp_path / "latest.json").write_text(json.dumps(release))
    app = FastAPI()
    app.state = env.app.state
    for r in (desktop_download.router, updates_router):
        app.include_router(r)
    desktop_download._bad.clear()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://smara.test")


async def ask(env, text="desktop"):
    await dispatch(env.app, owner(f"dd-{next(_ids)}", text))
    return env.app.state.wa.sent[-1]["text"]["body"]


def token_in(reply):
    return parse_qs(urlparse(next(w for w in reply.split() if "/desktop/get" in w)).query)["t"][0]


async def test_a_known_person_asking_in_chat_gets_a_link_and_the_plain_truth(env, tmp_path):
    set_up(env, tmp_path)
    reply = await ask(env)
    token = token_in(reply)
    assert "Windows protected your PC" in reply and "More info" in reply and "Run anyway" in reply
    assert "login" in reply and "YES" in reply
    rows = await one(env.pool, "SELECT * FROM desktop_download_links")
    assert rows["token_hash"] == desktop_download._hash(token) and token not in json.dumps(rows, default=str)
    assert rows["max_uses"] == desktop_download.MAX_USES and rows["uses"] == 0


async def test_the_link_downloads_the_current_installer_a_few_times_and_then_stops(env, tmp_path):
    http = set_up(env, tmp_path)
    token = token_in(await ask(env))
    async with http:
        page = await http.get(f"/desktop/get?t={token}")
        assert page.status_code == 200 and "More info" in page.text and "Download the installer" in page.text
        assert (await one(env.pool, "SELECT uses FROM desktop_download_links"))["uses"] == 0     # looking at the page costs nothing
        for _ in range(desktop_download.MAX_USES):
            got = await http.post("/desktop/get", content=f"t={token}".encode(), headers=FORM)
            assert got.status_code == 200 and got.content == b"MZ installer"
            assert "attachment" in got.headers["content-disposition"] and got.headers["cache-control"] == "no-store"
        assert (await http.post("/desktop/get", content=f"t={token}".encode(), headers=FORM)).status_code == 404
        assert (await http.get(f"/desktop/get?t={token}")).status_code == 404


async def test_an_expired_link_is_refused(env, tmp_path):
    http = set_up(env, tmp_path)
    token = token_in(await ask(env))
    async with env.pool.connection() as conn:
        await conn.execute("UPDATE desktop_download_links SET expires_at = now() - interval '1 minute'")
    async with http:
        assert (await http.get(f"/desktop/get?t={token}")).status_code == 404
        assert (await http.post("/desktop/get", content=f"t={token}".encode(), headers=FORM)).status_code == 404


async def test_a_new_link_replaces_the_old_one_and_each_person_gets_a_few_a_day(env, tmp_path):
    http = set_up(env, tmp_path)
    first = token_in(await ask(env))
    second = token_in(await ask(env))
    async with http:
        assert (await http.get(f"/desktop/get?t={first}")).status_code == 404
        assert (await http.get(f"/desktop/get?t={second}")).status_code == 200
    for _ in range(desktop_download.MAX_LINKS_PER_DAY):
        reply = await ask(env)
    assert "/desktop/get" not in reply and "already asked" in reply


async def test_nothing_is_offered_before_a_release_exists_or_to_a_shop_not_in_the_beta(env, tmp_path):
    set_up(env, tmp_path, release=None)
    assert desktop_download.NOT_READY == await ask(env)
    set_up(env, tmp_path, beta="")
    assert desktop_download.NOT_OPEN == await ask(env)
    assert (await one(env.pool, "SELECT count(*) AS n FROM desktop_download_links"))["n"] == 0
