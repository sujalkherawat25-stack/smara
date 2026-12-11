"""The chat word "desktop" against the real database: anyone who writes it gets the public page and the sign-in steps, and no link is stored."""
from test_agent_db import env, one, owner  # noqa: F401,F811

from src.ingest.dispatch import dispatch


async def test_writing_desktop_in_chat_gets_the_public_page_and_the_sign_in_steps(env, tmp_path):
    from dataclasses import replace
    import json
    env.app.state.settings = replace(env.app.state.settings, desktop_releases_dir=str(tmp_path), public_base_url="https://smara.test/smara")
    (tmp_path / "Smara Desktop_0.2.7_x64-setup.exe").write_bytes(b"MZ")
    (tmp_path / "latest.json").write_text(json.dumps({"version": "0.2.7", "file": "Smara Desktop_0.2.7_x64-setup.exe", "signature": "c2ln"}))
    await dispatch(env.app, owner("dd-1", "desktop"))
    reply = env.app.state.wa.sent[-1]["text"]["body"]
    assert "https://smara.test/smara/windows" in reply and "Run anyway" in reply and "Sign in" in reply and "tap Yes" in reply
    assert (await one(env.pool, "SELECT count(*) AS n FROM desktop_download_links"))["n"] == 0
