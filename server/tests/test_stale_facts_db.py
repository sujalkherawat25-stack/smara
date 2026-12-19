"""A changed fact replaces the old one even when the old one is many saves back, and a repeating task does not freeze a fact.

One person told Smara her merged-PR count had gone from 13 to 15. By then the '13' fact was 35 saves old and off the list
the memory pass reads, so the new count was filed under a second topic and both stayed current; her daily task also carried
'13 merged PRs' in its own saved words, so every run wrote 13 into her drafts."""
from test_agent_db import env  # noqa: F401
from test_rules_replace_db import PassLLM, facts_rows, turn

from src import facts
from src.agent import memory_pass


async def _old_count_then_filler(env, n=40):
    await facts.upsert(env.pool, env.t.id, None, "merged_prs", "Owner has 13 merged PRs: 6 Puppeteer, 4 Chrome DevTools MCP.", "")
    for i in range(n):
        await facts.upsert(env.pool, env.t.id, None, f"note_{i}", f"Unrelated note number {i} about deadlines.", "")


async def test_an_old_topic_is_still_offered_when_the_owner_talks_about_it(env):
    await _old_count_then_filler(env)
    shown = await facts.topics(env.pool, env.t.id, about="Yes, 15 merged PRs now, two more in Canonical")
    assert len(shown) == facts.TOPICS_SHOWN + 1 and shown[-1]["topic"] == "merged_prs"
    plain = await facts.topics(env.pool, env.t.id)
    assert "merged_prs" not in {r["topic"] for r in plain}                       # only the words bring it back
    assert len(await facts.topics(env.pool, env.t.id, about="the the and")) == facts.TOPICS_SHOWN


async def test_the_memory_pass_sees_the_old_topic_and_the_new_count_replaces_the_old_one(env):
    await _old_count_then_filler(env)
    llm = PassLLM([{"party": "shop", "topic": "merged_prs", "fact": "Owner has 15 merged PRs.", "said": "15 merged", "rule": False}])
    env.app.state.llm = llm
    await memory_pass.remember_from_turn(env.app, env.t.id, "s1", turn("Yes, 15 merged PRs now, 2 more in Canonical"))
    assert "merged_prs | shop | Owner has 13 merged PRs" in llm.asked[0][1]
    rows = [r for r in await facts_rows(env) if r["topic"].startswith("merged")]
    assert len(rows) == 1 and rows[0]["text"] == "Owner has 15 merged PRs."
    assert rows[0]["superseded"][0].startswith("Owner has 13 merged PRs")
