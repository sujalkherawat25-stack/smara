"""What a new person reads first, and what Smara knows about itself. No database. Names are made up.

Seen live (Dec 2026): 10 of 30 people read the welcome and never wrote, most of them from the waitlist, whose welcome asked
nothing. So there is one welcome for every way in, it names what people really use Smara for, it asks one easy question with
three taps, and it never makes the language a gate."""
import pytest

from src import identity, prefs
from src.agent.prompt import newcomer_block
from src.ingest import admin_wa, onboarding, telegram_onboarding


def test_every_way_in_is_welcomed_with_the_same_words():
    plain = identity.welcome("Asha")
    assert onboarding.welcome_done("Asha Verma") == plain                       # only the first name is used
    waited = admin_wa.approved_message("Asha Verma")
    assert waited == identity.welcome("Asha", after_wait=True) and waited.startswith("🎉 Hey Asha, you're in!")
    for text in (plain, waited):
        assert "I'm Smara" in text and "What do you do" in text and "Tap one below" in text


def test_the_welcome_is_a_short_hello_that_asks_about_them_not_a_feature_list():
    # 17 Dec 2026, the owner: the old welcome (about 900 characters) was too long and read like an AI
    for text in (identity.welcome(""), identity.welcome("A" * 40), identity.welcome("A" * 40, after_wait=True)):
        assert len(text) < 400
        assert identity.CAN_DO not in text and "•" not in text
    card = identity.role_card("919000000001", identity.welcome("A" * 40, after_wait=True))
    assert card["interactive"]["body"]["text"] == identity.welcome("A" * 40, after_wait=True)    # nothing was cut off


def test_the_three_taps_are_the_same_on_whatsapp_and_telegram_and_each_has_words_of_its_own():
    card = identity.role_card("919000000001", "x")
    buttons = card["interactive"]["action"]["buttons"]
    assert [b["reply"]["id"] for b in buttons] == ["role:student", "role:job", "role:business"]
    assert all(len(b["reply"]["title"]) <= 20 for b in buttons)                  # WhatsApp cuts a longer title
    keys = telegram_onboarding.ROLE_KEYS["inline_keyboard"][0]
    assert [k["callback_data"] for k in keys] == [b["reply"]["id"] for b in buttons]
    for ref, _ in identity.ROLE_BUTTONS:
        assert ref.split(":", 1)[1] in identity.ROLE_TAPS and ref.split(":", 1)[1] in prefs.ROLES


def test_the_language_is_never_a_gate_but_a_named_one_is_still_kept_to():
    for text in (identity.welcome("Asha"), identity.welcome("Asha", after_wait=True)):
        assert "which language" not in text.lower() and "First," not in text
        assert "English, Hindi, Hinglish or any language" in text
        # a bare 'Hindi' after the welcome is still taken as the choice: prefs.choose looks for both words in Smara's last message
        assert all(word in text.lower() for word in ("hinglish", "english"))
    fresh = " ".join(newcomer_block(1, language_chosen=False).split())
    assert "you do not ask which one" in fresh and "set_reply_style" in fresh


def test_a_bare_greeting_is_answered_with_the_welcomes_own_question_not_a_second_pitch():
    block = " ".join(newcomer_block(1).split())
    assert "only a greeting" in block and "what they do or what is keeping them busy" in block
    assert "Do not list what you can do" in block and "'what would you like to do today'" in block


def test_the_welcome_is_for_anyone():
    text = identity.welcome("Asha")
    for word in ("GST", "Tally", "ledger", "invoice", "dues", "baaki", "udhaar", "business", "shop"):
        assert word.lower() not in text.lower(), word


def test_once_smara_knows_them_it_suggests_concrete_things_that_fit_and_offers_to_start_one():
    block = " ".join(newcomer_block(2).split())
    assert "suggest two or three specific things" in block and "offer to start one right now" in block
    assert "never generic" in block and "Only things your tools really do today" in block
    assert identity.STORE_URL in block                              # the Windows app, when their work lives on a PC


def test_the_waitlist_replies_say_the_same_thing_as_the_welcome():
    for text in (onboarding.INVITE_ONLY, telegram_onboarding.NOT_INVITED):
        assert identity.ABOUT in text


# ------------------------------------------------------------------------------------------------- what Smara knows about itself
def test_smara_knows_it_has_no_announced_price_and_never_to_name_one():
    k = " ".join(identity.self_knowledge().split())
    assert "No price for later has been announced" in k and "never name a figure" in k and identity.EMAIL in k
    assert "₹" not in k and "Rs " not in k and "per month" not in k.lower()


def test_smara_knows_about_regular_messages_and_the_whatsapp_24_hour_rule():
    k = " ".join(identity.self_knowledge().split())
    assert "every morning or every week" in k and "schedule_followup" in k and "stops when they say so" in k
    assert "within 24 hours of the person's last message" in k and "arrives when they next write" in k
    assert "Telegram has no such limit" in k and "sending 'telegram' on WhatsApp connects it" in k
    assert "Never offer to move a reminder to Telegram yourself" in k


def test_smara_knows_what_it_keeps_and_how_to_erase_it():
    k = " ".join(identity.self_knowledge().split())
    assert "What Smara keeps about them" in k and "'delete my data' erases everything it holds" in k
    assert "'style'" in k and identity.COMMANDS in identity.self_knowledge()


def test_self_knowledge_is_plain_text_the_prompt_can_carry():
    k = identity.self_knowledge()
    assert "{" not in k and "}" not in k
    assert identity.self_knowledge() in identity.prompt_block()


# ------------------------------------------------------------------------------------------------- the brief is offered at the right time
def student(**kw):
    return {**prefs.DEFAULT, "role": "student", "role_confirmed": True, "brief_offered": False, **kw}


@pytest.mark.parametrize("p, messages, due", [
    (student(), prefs.BRIEF_AFTER, True),
    (student(), prefs.BRIEF_AFTER - 1, False),               # the first answers are for what they asked
    (student(), None, False),                                # a scheduled run or a customer chat: no offer
    (student(role_confirmed=False), 10, False),              # a guess is not enough
    (student(brief_offered=True), 10, False),                # once
    (student(role="exploring"), 10, False),                  # no brief fits
    (student(role=""), 10, False),
])
def test_when_a_brief_is_due(p, messages, due):
    assert prefs.brief_due(p, messages) is due


def test_the_offer_reaches_the_instructions_only_when_it_is_due():
    assert "A regular message they may like" in prefs.prompt_block(student(), messages=prefs.BRIEF_AFTER)
    assert "A regular message they may like" not in prefs.prompt_block(student(), messages=1)
    assert "A regular message they may like" not in prefs.prompt_block(student())


def test_the_operator_summary_has_no_percent_sign_in_its_queries():
    """Its queries run with an (empty) parameter tuple, so psycopg reads every % as a placeholder: a LIKE 'tg%' once broke the
    whole summary. Use left(), starts_with() or a bound value instead."""
    from pathlib import Path

    from src import ops_summary
    assert "%" not in Path(ops_summary.__file__).read_text(encoding="utf-8")
