"""Smara Desktop uses Smara's own model with its owner token: OpenAI-compatible, shared daily budget, no token = no model."""
import json

import httpx
from fastapi import FastAPI
from test_agent_db import ScriptLLM, call, env, one, say  # noqa: F401
from test_desktop_approvals_db import owner_token

from src.bridge.device_api import router as device_router
from src.bridge.llm_proxy import router as llm_router
from src.config import Settings

URL = "/bridge/llm/v1/chat/completions"
BODY = {"model": "anything", "messages": [{"role": "user", "content": "hi"}]}


def api(env):
    app = FastAPI()
    app.state = env.app.state
    app.include_router(device_router)
    app.include_router(llm_router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bridge.test")


async def test_no_or_wrong_token_gets_no_model(env):
    async with api(env) as http:
        assert (await http.post(URL, json=BODY)).status_code == 401
        assert (await http.post(URL, json=BODY, headers={"Authorization": "Bearer sma_nope"})).status_code == 401


async def test_an_owner_token_gets_an_openai_style_answer_and_the_usage_is_counted(env):
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        env.app.state.llm = ScriptLLM(say("Namaste"))
        r = await http.post(URL, json=BODY, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["object"] == "chat.completion" and data["choices"][0]["message"]["content"] == "Namaste"
        assert data["choices"][0]["finish_reason"] == "stop"
        row = await one(env.pool, "select count(*) n from llm_usage where tenant_id = %s and model like 'desktop:%%'", env.t.id)
        assert row["n"] == 1


async def test_tool_calls_and_streaming_come_back_in_the_openai_shape(env):
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        env.app.state.llm = ScriptLLM(call("read_file", path="a.txt"))
        r = await http.post(URL, json={**BODY, "stream": True, "tools": [{"type": "function", "function": {"name": "read_file"}}]},
                            headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200
        events = [line[6:] for line in r.text.splitlines() if line.startswith("data: ")]
        assert events[-1] == "[DONE]"
        chunk = json.loads(events[0])
        assert chunk["choices"][0]["finish_reason"] == "tool_calls"
        assert chunk["choices"][0]["delta"]["tool_calls"][0]["function"]["name"] == "read_file"


async def test_the_daily_budget_is_shared_with_the_chat(env):
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        env.app.state.settings = Settings(**{**env.app.state.settings.__dict__, "owner_daily_tokens": 1000})
        async with env.pool.connection() as c:              # the owner's WhatsApp/Telegram chat already used it up today
            await c.execute("insert into llm_usage (tenant_id, model, total_tokens) values (%s, 'chat', 1000)", (env.t.id,))
        env.app.state.llm = ScriptLLM(say("no"))
        r = await http.post(URL, json=BODY, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 429 and "limit" in r.json()["error"]["message"]


class PictureLLM(ScriptLLM):
    """The chat's model plus Gemma 4, asked for by name (Smara for Windows finding a button on a screenshot)."""

    def __init__(self, *steps):
        super().__init__(*steps)
        self.looked = []

    async def picture(self, model, messages, max_tokens=600):
        self.looked.append((model, max_tokens, json.loads(json.dumps(messages))))
        return {"content": '{"found": true, "label": "Close", "box_2d": [10, 900, 60, 950]}',
                "_usage": {"model": model, "prompt": 900, "completion": 30, "total": 930}}


SHOT = {"model": "gemma4", "max_tokens": 400, "messages": [{"role": "user", "content": [
    {"type": "text", "text": "Where is the X that closes the popup?"},
    {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]}]}


async def test_gemma4_is_asked_for_by_name_like_smaras_own_model_and_counted_the_same_way(env):
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        env.app.state.llm = llm = PictureLLM()
        r = await http.post(URL, json=SHOT, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200, r.text
        assert r.json()["model"] == "gemma4" and '"found": true' in r.json()["choices"][0]["message"]["content"]
        model, room, messages = llm.looked[0]
        assert model == "gemma4" and room == 400 and messages[0]["content"][1]["type"] == "image_url"   # the picture itself
        assert llm.seen == []                                                     # the chat's model was not used
        row = await one(env.pool, "select model, caller, total_tokens from llm_usage where tenant_id = %s", env.t.id)
        assert (row["model"], row["caller"], row["total_tokens"]) == ("desktop:gemma4", "desktop-look", 930)
        listed = (await http.get("/bridge/llm/v1/models", headers={"Authorization": f"Bearer {token}"})).json()["data"]
        assert [m["id"] for m in listed] == ["smara", "gemma4"]


async def test_gemma4_takes_no_tools_and_any_other_name_is_smaras_own_model(env):
    async with api(env) as http:
        token, _ = await owner_token(env, http)
        env.app.state.llm = llm = PictureLLM(say("Namaste"))
        r = await http.post(URL, json={**SHOT, "tools": [{"type": "function", "function": {"name": "read_file"}}]},
                            headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 400 and llm.looked == []
        r = await http.post(URL, json={**BODY, "model": "gpt-9"}, headers={"Authorization": f"Bearer {token}"})
        assert r.json()["model"] == "smara" and r.json()["choices"][0]["message"]["content"] == "Namaste" and llm.looked == []


async def test_a_third_call_at_once_waits_its_turn_instead_of_failing(env):
    """31 Dec 2026: three employees on one PC; the third call got 429 at once and a whole job ended as failed."""
    import asyncio

    from src.bridge import llm_proxy

    class SlowLLM(ScriptLLM):
        async def chat(self, *args, **kwargs):
            await asyncio.sleep(0.4)
            return await super().chat(*args, **kwargs)

    async with api(env) as http:
        token, _ = await owner_token(env, http)
        env.app.state.llm = SlowLLM(say("one"), say("two"), say("three"))
        headers = {"Authorization": f"Bearer {token}"}
        answers = await asyncio.gather(*(http.post(URL, json=BODY, headers=headers) for _ in range(3)))
        assert [a.status_code for a in answers] == [200, 200, 200], [a.text for a in answers]
        assert env.app.state.desktop_llm_busy[str(env.t.id)] == 0

        env.app.state.desktop_llm_busy[str(env.t.id)] = llm_proxy.IN_FLIGHT     # a full house that never frees up
        env.app.state.desktop_llm_waiting[str(env.t.id)] = llm_proxy.MAX_WAITING
        r = await http.post(URL, json=BODY, headers=headers)
        assert r.status_code == 429 and "several requests" in r.json()["error"]["message"]
