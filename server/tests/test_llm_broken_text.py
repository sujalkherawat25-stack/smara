"""Half an emoji must not stop a model call. Found 24 Dec 2026: a web page's text was cut in the middle of an emoji, the request could
not be encoded, and the whole job failed until its retry."""
import json

from tests.test_llm_pool import make_llm, ok

HIGH, LOW = "\ud83c", "\udf89"                              # the two halves of one emoji


async def sent_for(user):
    seen = []

    def handler(req):
        seen.append(json.loads(req.content.decode("utf-8")))
        return ok()

    llm = await make_llm(["k"], handler)
    try:
        assert await llm.json("system", user) == {"ok": True}
    finally:
        await llm.aclose()
    return seen[0]["messages"][1]["content"]


async def test_half_an_emoji_is_replaced_and_the_rest_of_the_text_is_kept():
    assert await sent_for(f"Sale today {HIGH}") == "Sale today \ufffd"
    assert await sent_for(f"{LOW} \u0926\u093e\u092e \u20b9500") == "\ufffd \u0926\u093e\u092e \u20b9500"


async def test_two_halves_side_by_side_become_the_emoji_again():
    assert await sent_for(f"Party {HIGH}{LOW}") == "Party \U0001f389"


async def test_a_picture_message_is_cleaned_inside_its_parts():
    parts = [{"type": "text", "text": f"look {HIGH}"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}]
    assert await sent_for(parts) == [{"type": "text", "text": "look \ufffd"}, parts[1]]


async def test_ordinary_text_is_sent_unchanged():
    text = 'Diwali \U0001f389 \u20b9500 "quoted" back\\slash and a written \\ud83c'
    assert await sent_for(text) == text
