"""The app itself starts, answers its health page and stops. Found 24 Dec 2026: a name used only in the startup code was never
imported; every other test passed, and the new version could not start on the server (which went back to the old one by itself)."""
import asyncio
import os

import httpx
import pytest

DB = os.environ.get("TEST_DATABASE_URL")


@pytest.mark.skipif(not DB, reason="needs TEST_DATABASE_URL")
async def test_the_app_starts_answers_and_stops(monkeypatch, tmp_path):
    for name in ("TELEGRAM_BOT_TOKEN", "LLM_BASE_URL", "LLM_API_KEY", "WA_ACCESS_TOKEN", "WA_PHONE_NUMBER_ID"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("DATABASE_URL", DB)
    monkeypatch.setenv("CONTINUUM_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OWNER_FILES_DIR", str(tmp_path / "owner-files"))
    monkeypatch.setenv("SANDBOX_MODE", "local")
    monkeypatch.setenv("SANDBOX_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("BROWSER_PROFILE_ROOT", str(tmp_path / "profiles"))
    from src import main

    async def no_reminders(_app):                       # the scheduler would act on whatever other tests left in the database
        await asyncio.sleep(3600)
    monkeypatch.setattr(main, "run_forever", no_reminders)
    async with main.app.router.lifespan_context(main.app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(main.app), base_url="http://test") as client:
            page = await client.get("/healthz")
    assert page.json()["db"] is True and page.json()["sandbox"] is True
