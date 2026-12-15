"""The plain words that answer a card, and the 'earlier' words the claim check reads (no database)."""
import pytest

from src.agent import claim_check, waiting_cards


@pytest.mark.parametrize("said,want", [("Yes", True), ("yes!", True), ("Haan", True), ("ok.", True), ("kar do", True), ("👍", True),
                                      ("no", False), ("Nahi", False), ("mat karo", False), ("cancel", False),
                                      ("yes but change the amount", None), ("what is this?", None), ("", None)])
def test_only_a_plain_yes_or_no_answers_a_card(said, want):
    assert waiting_cards.typed_answer(said) is want


def test_a_line_about_an_earlier_day_reads_as_earlier():
    assert claim_check._PAST.search("the filled form is in your Chrome tab (from 12 Dec)")
    assert claim_check._PAST.search("I sent it on 9 December")
    assert not claim_check._PAST.search("I will send it at 8:30 tomorrow")
