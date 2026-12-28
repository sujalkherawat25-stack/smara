"""A changed fact is written into the saved tasks that still carry the old value (no database; see test_task_facts_db)."""
import asyncio

from src.agent import task_facts as tf

OLD13 = "Owner has 13 merged PRs: 6 Puppeteer, 4 Chrome DevTools MCP, 1 each sentence-transformers, DeepEval, Canonical."
OLD15 = "Owner has 15 merged PRs: 10 Google (6 Puppeteer, 4 Chrome DevTools MCP), 2 Canonical Pebble, 1 Canonical ops."
NEW = "The owner has 16 merged PRs: Puppeteer 6, Chrome DevTools MCP 4, Canonical 3, sentence-transformers 1, DeepEval 1, PipeCD 1."
TASK = ("Daily opportunity hunt: find paid QA projects and vacancies. She is a fresher QA engineer (13 merged PRs: "
        "Puppeteer, Chrome DevTools MCP, sentence-transformers, DeepEval, Canonical). Send her the list with drafts.")
FIXED = TASK.replace("13 merged PRs: Puppeteer, Chrome DevTools MCP, sentence-transformers, DeepEval, Canonical",
                     "16 merged PRs: Puppeteer 6, Chrome DevTools MCP 4, Canonical 3, sentence-transformers 1, DeepEval 1, PipeCD 1")
OLDS = " | ".join([OLD15, OLD13])


class FakeLLM:
    enabled = True

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    async def json(self, system, user, **kw):
        self.asked.append(user)
        return {"instruction": self.answers.pop(0)}


def test_a_task_that_carries_any_older_value_is_found_and_an_unrelated_one_is_not():
    assert tf.mentions(TASK, OLDS, NEW)                       # the task says 13, the value just replaced said 15
    assert not tf.mentions(TASK, OLD15, NEW)                  # which is why every earlier value is compared
    assert not tf.mentions("Remind me to pay 13 rupees to the milkman", OLDS, NEW)
    assert not tf.mentions(FIXED, OLDS, NEW)                  # already current


def test_a_rewrite_must_drop_the_old_number_and_keep_the_rest():
    assert tf.clean(TASK, FIXED, OLDS, NEW)
    assert not tf.clean(TASK, TASK, OLDS, NEW)                                   # unchanged
    assert not tf.clean(TASK, FIXED + " Earlier it was 13 merged PRs.", OLDS, NEW)   # old number still there
    assert not tf.clean(TASK, "16 merged PRs.", OLDS, NEW)                       # most of the task lost
    assert not tf.clean(TASK, "", OLDS, NEW)


def test_the_model_rewrite_is_used_when_clean():
    llm = FakeLLM(FIXED)
    assert asyncio.run(tf._rewrite(llm, TASK, OLDS, NEW, OLD15)) == FIXED
    assert "Old fact: " + OLD15 in llm.asked[0] and "New fact: " + NEW in llm.asked[0]


def test_a_bad_rewrite_is_retried_once_then_the_new_value_goes_in_front():
    llm = FakeLLM(TASK, TASK + " Still 13 merged PRs.")
    out = asyncio.run(tf._rewrite(llm, TASK, OLDS, NEW, OLD15))
    assert len(llm.asked) == 2
    assert out.startswith("[Changed since this was saved: " + NEW) and out.endswith(TASK)


def test_without_a_model_the_new_value_goes_in_front():
    out = asyncio.run(tf._rewrite(None, TASK, OLDS, NEW, OLD15))
    assert out == tf.NOTE.format(new=NEW) + TASK


def test_a_task_the_model_says_does_not_carry_the_fact_is_left_alone():
    # 25 Dec 2026: "news at 8:30 and share market news at 9:00" became "... and ET news at 10:00"; the 9:00 share market
    # reminder shares those words but carries no outdated value. The model returned it unchanged, as it is told to, and the
    # code put a note about the 10:00 news in front of it anyway.
    old = "Owner wants insurance news daily at 8:30 and share market news at 9:00 on WhatsApp."
    new = "Owner wants insurance news daily at 8:30, share market news at 9:00 and ET breaking news at 10:00 on WhatsApp, as PDF."
    task = "Share market news bhejo: Sensex, Nifty, bank stocks, market reaction - owner ko WhatsApp par PDF mein."
    llm = FakeLLM(task)
    assert asyncio.run(tf._rewrite(llm, task, old, new, old)) == task
    assert len(llm.asked) == 1                                               # not asked again, and no note added


def test_only_the_notes_for_earlier_values_of_this_fact_come_off():
    other = "Owner's shop is at 12 MG Road."
    noted = tf.NOTE.format(new=OLD15) + tf.NOTE.format(new=other) + tf.NOTE.format(new=OLD13) + TASK
    assert tf.without_notes(noted, [OLD15, OLD13]) == tf.NOTE.format(new=other) + TASK
    assert tf.without_notes(TASK, [OLD15, OLD13]) == TASK
