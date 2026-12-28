"""When the owner changes a saved fact, the pending repeating task that still says the old value is corrected in the database."""
import json

from test_agent_db import env  # noqa: F401
from test_rules_replace_db import turn

from src import facts
from src.agent import memory_pass

TASK = ("Daily opportunity hunt: find paid QA projects. She is a fresher QA engineer (13 merged PRs: Puppeteer, "
        "Chrome DevTools MCP). Send her the list.")
FIXED = TASK.replace("13 merged PRs", "16 merged PRs")


class LLM:
    """Plays both models: the memory pass (facts) and the task rewrite (instruction)."""
    enabled = True

    def __init__(self, fact, rewrite):
        self.fact, self.rewrite, self.rewrites = fact, rewrite, 0

    async def json(self, system, user, **kw):
        if "saved task's instruction" in system:
            self.rewrites += 1
            return {"instruction": self.rewrite}
        return {"facts": [self.fact]}


async def _task(env, instruction, status="PENDING", tenant=None):
    async with env.pool.connection() as c:
        row = await (await c.execute(
            "INSERT INTO agent_tasks (tenant_id, run_at, kind, payload, status) VALUES (%s, now() + interval '1 day', "
            "'followup', %s, %s) RETURNING id", ((tenant or env.t).id, json.dumps({"instruction": instruction,
                                                 "owner_said": "every day", "recur": {"every": "daily"}}), status))).fetchone()
    return row["id"]


async def _instruction(env, tid):
    async with env.pool.connection() as c:
        return (await (await c.execute("SELECT payload->>'instruction' AS i FROM agent_tasks WHERE id = %s", (tid,))).fetchone())["i"]


async def test_a_changed_count_is_written_into_the_pending_task_that_still_says_the_older_one(env):
    await facts.upsert(env.pool, env.t.id, None, "merged_prs", "Owner has 13 merged PRs: Puppeteer and Chrome DevTools MCP.", "")
    await facts.upsert(env.pool, env.t.id, None, "merged_prs", "Owner has 15 merged PRs: Puppeteer and Chrome DevTools MCP.", "")
    pending, done = await _task(env, TASK), await _task(env, TASK, status="DONE")
    other_shop = await _task(env, TASK, tenant=env.other)
    unrelated = await _task(env, "Call mom at 13:00 on Sunday")
    env.app.state.llm = llm = LLM({"party": "shop", "topic": "merged_prs", "fact": "Owner has 16 merged PRs: Puppeteer and "
                                   "Chrome DevTools MCP.", "said": "16 merged", "rule": False}, FIXED)
    await memory_pass.remember_from_turn(env.app, env.t.id, "s1", turn("Ab 16 merged PRs ho gaye, Puppeteer aur Chrome DevTools MCP"))
    assert await _instruction(env, pending) == FIXED and llm.rewrites == 1
    assert await _instruction(env, done) == TASK                   # history is left as it was
    assert await _instruction(env, other_shop) == TASK             # another person's task is never touched
    assert await _instruction(env, unrelated) == "Call mom at 13:00 on Sunday"


async def test_when_the_rewrite_keeps_the_old_number_the_new_value_is_put_in_front(env):
    await facts.upsert(env.pool, env.t.id, None, "merged_prs", "Owner has 13 merged PRs: Puppeteer and Chrome DevTools MCP.", "")
    pending = await _task(env, TASK)
    env.app.state.llm = LLM({"party": "shop", "topic": "merged_prs", "fact": "Owner has 16 merged PRs: Puppeteer and Chrome "
                             "DevTools MCP.", "said": "16 merged", "rule": False}, TASK)
    await memory_pass.remember_from_turn(env.app, env.t.id, "s1", turn("Ab 16 merged PRs ho gaye, Puppeteer aur Chrome DevTools MCP"))
    got = await _instruction(env, pending)
    assert got.startswith("[Changed since this was saved: Owner has 16 merged PRs") and got.endswith(TASK)


async def test_a_newer_value_replaces_the_note_left_for_the_older_one(env):
    # 27 Dec 2026: one daily task carried three notes, each saying 'N, up from N-1', and
    # the old numbers in them meant no rewrite could ever come out clean again.
    def fact(n):
        return {"party": "shop", "topic": "merged_prs", "fact": f"Owner has {n} merged PRs: Puppeteer and Chrome DevTools MCP.",
                "said": f"{n} merged", "rule": False}
    await facts.upsert(env.pool, env.t.id, None, "merged_prs", "Owner has 13 merged PRs: Puppeteer and Chrome DevTools MCP.", "")
    pending = await _task(env, TASK)
    for n in (16, 17):                         # the model keeps the old number both times: each time a note goes in front
        env.app.state.llm = LLM(fact(n), TASK)
        await memory_pass.remember_from_turn(env.app, env.t.id, "s1", turn(f"Ab {n} merged PRs ho gaye, Puppeteer aur Chrome DevTools MCP"))
    got = await _instruction(env, pending)
    assert got.count("[Changed since this was saved") == 1 and "17 merged PRs" in got and "16 merged" not in got and got.endswith(TASK)
    env.app.state.llm = LLM(fact(18), TASK.replace("13 merged PRs", "18 merged PRs"))
    await memory_pass.remember_from_turn(env.app, env.t.id, "s1", turn("Ab 18 merged PRs ho gaye, Puppeteer aur Chrome DevTools MCP"))
    assert await _instruction(env, pending) == TASK.replace("13 merged PRs", "18 merged PRs")    # a clean rewrite, no notes left
