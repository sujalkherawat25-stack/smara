"""Text from outside can end in half a character (an emoji cut in two by a page cut to length). Postgres accepts no half
characters, so before the fix one such page failed the save of a whole conversation and left it stuck as RUNNING."""
import json

from test_agent_db import OWNER, ScriptLLM, call, env, one, owner, say  # noqa: F401

from src import agent_loop
from src.db import clean_text
from src.ingest.dispatch import dispatch

HALF = "\ud83c"                                    # the first half of a flag emoji, with no second half


def test_a_lone_half_is_replaced_and_whole_characters_are_kept():
    assert clean_text("job " + HALF + " x") == "job \ufffd x"
    assert clean_text("flag \ud83c\uddee\ud83c\uddf3") == "flag \U0001f1ee\U0001f1f3"          # a whole pair joins up
    assert clean_text("हिंदी ₹ 🎉") == "हिंदी ₹ 🎉"
    escaped = json.dumps({"t": "Remote " + "\U0001f1f2" + HALF})                                # how it sits in a saved chat
    assert json.loads(clean_text(escaped)) == {"t": "Remote \U0001f1f2\ufffd"}
    assert clean_text(r"a path C:\\ud83c stays") == r"a path C:\\ud83c stays"                 # an escaped backslash, not a half
    assert clean_text(r"\udc00 alone") == r"\ufffd alone"
    assert clean_text("plain") == "plain"


async def test_a_web_page_cut_inside_an_emoji_does_not_break_the_conversation(env, monkeypatch):
    async def search(app, ctx, args):
        return {"results": [{"title": "Job: Remote Full-Time \U0001f1f2" + HALF, "url": "https://example.com/job"}]}
    monkeypatch.setitem(agent_loop.EXECUTORS, "web_search", search)
    env.app.state.llm = ScriptLLM(call("web_search", query="remote jobs"), say("Found one: remote, full-time " + HALF))
    await dispatch(env.app, owner("h1", "remote jobs dhoondo " + HALF))

    row = await one(env.pool, "SELECT status, messages::text AS m FROM agent_sessions ORDER BY created_at DESC LIMIT 1")
    assert row["status"] == "DONE"
    assert "Remote Full-Time" in row["m"] and "\ufffd" in json.loads(row["m"])[-1]["content"]
    assert env.app.state.wa.sent[-1]["text"]["body"].startswith("Found one: remote, full-time")
    logged = await one(env.pool, "SELECT count(*) AS n FROM chat_messages WHERE content LIKE %s", "%remote jobs dhoondo%")
    assert logged["n"] == 1
