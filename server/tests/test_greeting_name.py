"""Greeting someone by their name, not by their title. Seen live: a person registered as "Dr ..." was welcomed with "Hi Dr!".
Both welcomes (a new person with a code, and the one after the waitlist) share one helper. No database; all names are made up."""
import pytest

from src import identity
from src.ingest import admin_wa, onboarding


@pytest.mark.parametrize("shown, greeted", [
    ("Dr Asha Verma", "Asha"),                  # the slip itself
    ("Dr. Asha Verma", "Asha"),                 # with a full stop
    ("DR ASHA VERMA", "ASHA"),                  # any case
    ("dr asha", "asha"),
    ("CA Rohan Mehta", "Rohan"),
    ("C.A. Rohan Mehta", "Rohan"),              # dotted letters
    ("c.a Rohan", "Rohan"),
    ("CA. Rohan", "Rohan"),
    ("Adv. Meera Iyer", "Meera"),
    ("Er Kabir Singh", "Kabir"),
    ("Prof. Dev Malhotra", "Dev"),
    ("Mr Imran Sheikh", "Imran"),
    ("MRS. Neha Rao", "Neha"),
    ("Ms Tara", "Tara"),
    ("Shri Ramesh Gupta", "Ramesh"),
    ("Smt. Sunita Devi", "Sunita"),
    ("Dr CA Asha Verma", "Asha"),               # more than one title
    ("Dr. (Mrs) Asha Verma", "Asha"),
    ("Dr.Asha Verma", "Asha"),                  # no space after the full stop
    ("  Dr   Asha  ", "Asha"),                  # stray spaces
    ("Asha Verma", "Asha"),                     # no title: unchanged
    ("Asha", "Asha"),                           # one word
    ("Asha,", "Asha"),                          # punctuation left on the word
    ("Doctor Rao", "Rao"),
    ("Mohammad Dravid", "Mohammad"),            # a name that only begins like a title is a name
    ("Drishti Shah", "Drishti"),
    ("Caroline Dsouza", "Caroline"),
    ("Mridula Nair", "Mridula"),
    ("Adventure Kumar", "Adventure"),
])
def test_the_greeting_skips_leading_titles_and_uses_the_next_word(shown, greeted):
    assert identity.greeting_name(shown) == greeted


@pytest.mark.parametrize("shown", ["Dr", "Dr.", "CA", "c.a.", "MRS", "Dr CA", "Dr. Mr.", "", "   ", None, "Friend", "..."])
def test_a_name_with_nothing_but_titles_is_greeted_without_a_name(shown):
    assert identity.greeting_name(shown) == ""


def test_both_welcomes_greet_by_the_name_after_the_title():
    for shown, first in (("Dr Asha Verma", "Asha"), ("CA Rohan Mehta", "Rohan"), ("Adv. Meera Iyer", "Meera"), ("Asha", "Asha")):
        assert onboarding.welcome_done(shown) == identity.welcome(first)
        assert admin_wa.approved_message(shown) == identity.welcome(first, after_wait=True)
        assert f"Hey {first}!" in onboarding.welcome_done(shown) and f"Hey {first}," in admin_wa.approved_message(shown)


def test_a_person_with_only_a_title_is_welcomed_with_no_name_in_both_welcomes():
    for shown in ("Dr", "CA.", "Friend", "", None):
        assert onboarding.welcome_done(shown) == identity.welcome("")
        assert admin_wa.approved_message(shown) == identity.welcome("", after_wait=True)
    assert onboarding.welcome_done("Dr").startswith("Hey! ")
    assert admin_wa.approved_message("CA").startswith("🎉 Hey, you're in!")
    for text in (onboarding.welcome_done("Dr"), admin_wa.approved_message("CA")):
        assert "Hey Dr" not in text and "Hey CA" not in text and "Hey !" not in text and "Hey ," not in text
