"""Files the owner sent in the chat go to their PC with the task that needs them, and only while it is open."""
import hashlib

import httpx
import pytest
from fastapi import FastAPI
from test_agent_db import env  # noqa: F401
from test_pc_tasks_db import ctx, pc

from src.agent.policy import SessionCtx
from src.bridge import pc_files, pc_tasks
from src.config import Settings
from src.ingest import owner_files


@pytest.fixture
def shop(env, tmp_path):  # noqa: F811
    env.app.state.settings = Settings(**{**env.app.state.settings.__dict__, "owner_files_dir": str(tmp_path)})
    env.keep = lambda name, data: owner_files.save(str(tmp_path), env.t.id, name, data)
    return env


def http(shop):
    app = FastAPI()
    app.state = shop.app.state
    app.include_router(pc_tasks.router)
    app.include_router(pc_files.router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bridge.test")


async def test_three_photos_with_the_same_name_arrive_in_order_with_their_task(shop):
    refs = [shop.keep("photo.jpg", f"picture {n}".encode()) for n in (1, 2, 3)]
    headers = await pc(shop)
    async with http(shop) as web:
        await web.post("/bridge/tasks/next?wait=0&inbox=1", headers=headers)
        who = SessionCtx("00000000-0000-0000-0000-000000000001", shop.t.id, "TRUSTED",
                         owner_last=f"[The owner attached a file: file_ref={refs[2]}; caption: -]")
        out = await pc_tasks.run_on_pc(shop.app, who, {"task": "Save the three photos in Telegram as instinct1 to 3", "chat_files": [refs[1], refs[0]]})
        assert out["files_from_chat"] == ["photo.jpg", "photo-2.jpg", "photo-3.jpg"]          # the third came from the owner's own words
        got = (await web.post("/bridge/tasks/next?wait=0&inbox=1", headers=headers)).json()
        assert [f["name"] for f in got["chat_files"]] == ["photo.jpg", "photo-2.jpg", "photo-3.jpg"]
        assert "local:" not in got["task"] and "file_ref=photo-3.jpg" in got["task"]          # a reference means nothing on the PC
        for n, f in enumerate(got["chat_files"]):
            data = (await web.get(f"/bridge/tasks/{got['task_id']}/chat-files/{n}", headers=headers)).content
            assert data == f"picture {n + 1}".encode() and hashlib.sha256(data).hexdigest() == f["sha256"]
        assert (await web.get(f"/bridge/tasks/{got['task_id']}/chat-files/3", headers=headers)).status_code == 404


async def test_only_this_shops_pc_gets_them_and_only_while_the_task_is_open(shop):
    ref = shop.keep("bill.pdf", b"%PDF bill")
    headers = await pc(shop)
    out = await pc_tasks.run_on_pc(shop.app, ctx(shop), {"task": "print the bill", "chat_files": [ref]})
    path = f"/bridge/tasks/{out['task_id']}/chat-files"
    async with http(shop) as web:
        assert (await web.get(path)).status_code == 401 and (await web.get(path + "/0")).status_code == 401
        assert (await web.get(path + "/0", headers=headers)).content == b"%PDF bill"
        await pc_tasks.stop_open(shop.app, shop.t.id)
        assert (await web.get(path, headers=headers)).status_code == 410
        assert (await web.get(path + "/0", headers=headers)).status_code == 410


async def test_an_old_smara_on_the_pc_is_told_plainly_instead_of_searching(shop):
    ref = shop.keep("photo.jpg", b"x")
    headers = await pc(shop)
    waiting = await pc_tasks.run_on_pc(shop.app, ctx(shop), {"task": "save this photo", "chat_files": [ref]})     # PC off: not known yet
    async with http(shop) as web:
        got = (await web.post("/bridge/tasks/next?wait=0&files=1&notes=1", headers=headers)).json()
        assert got["task_id"] == waiting["task_id"] and "do not search for them" in got["task"] and "chat_files" not in got
    again = await pc_tasks.run_on_pc(shop.app, ctx(shop), {"task": "save this photo", "chat_files": [ref]})
    assert "too old to receive files" in again["error"] and "task_id" not in again
    assert (await pc_tasks.run_on_pc(shop.app, ctx(shop), {"task": "list my Downloads"}))["task_id"]               # other work still goes


async def test_a_photo_sent_while_the_pc_works_goes_into_the_running_task(shop):
    first, second = shop.keep("photo.jpg", b"one"), shop.keep("photo.jpg", b"two")
    headers = await pc(shop)
    async with http(shop) as web:
        await web.post("/bridge/tasks/next?wait=0&notes=1&inbox=1", headers=headers)
        out = await pc_tasks.run_on_pc(shop.app, ctx(shop), {"task": "save the photos", "chat_files": [first]})
        await web.post("/bridge/tasks/next?wait=0&notes=1&inbox=1", headers=headers)
        more = await pc_tasks.run_on_pc(shop.app, ctx(shop), {"task": "this one too", "follow_up": True, "chat_files": [first, second]})
        assert more["task_id"] == out["task_id"] and "running" in more["added_to"]
        names = [f["name"] for f in (await web.get(f"/bridge/tasks/{out['task_id']}/chat-files", headers=headers)).json()["files"]]
        assert names == ["photo.jpg", "photo-2.jpg"]


async def test_a_file_that_is_gone_or_made_up_starts_no_task(shop):
    await pc(shop)
    for bad, words in (("local:AAAAAAAAAAAAAAAAAAAA:x.pdf", "send it again"), ("C:/Users/me/x.pdf", "not a file_ref"), ("sandbox:1:x.pdf", "not a file_ref")):
        out = await pc_tasks.run_on_pc(shop.app, ctx(shop), {"task": "print this", "chat_files": [bad]})
        assert words in out["error"] and "task_id" not in out
    assert await pc_tasks.open_tasks(shop.pool, shop.t.id) == []
