"""Passwords, PINs, codes and card numbers pasted into chat are hidden; ordinary numbers and words are not."""
import pytest

from src.ingest.secrets_in_chat import asked_for_file_password, hide


@pytest.mark.parametrize("text, kind", [
    ("my password is Hunter2@x", "password"), ("password Hunter2@x", "password"), ("pwd:abc12345", "password"),
    ("Gmail password hai qwerty123", "password"), ("otp 482913", "one-time code"), ("OTP: 4829", "one-time code"),
    ("my upi pin is 1234", "PIN"), ("card 4111 1111 1111 1111", "card number"), ("cvv 123", "CVV"),
])
def test_secrets_are_hidden(text, kind):
    clean, kinds = hide(text)
    assert kind in kinds and f"[{kind} hidden]" in clean
    assert not any(secret in clean for secret in ("Hunter2", "abc12345", "qwerty123", "482913", "4829", "1234 ", "4111", " 123"))


@pytest.mark.parametrize("text", [
    "the password policy needs 8 chars", "forgot password for upwork", "pin code 302001", "Pincode: 302001",
    "pay 15000 by 20 Dec", "order 1234567890123 shipped", "login ABCD-EF12", "call me on 9876543210",
    "invoice 2026-1210 total 45,000",
])
def test_ordinary_messages_are_left_alone(text):
    assert hide(text) == (text, [])


def test_the_password_of_a_locked_file_smara_asked_for_is_kept():
    assert asked_for_file_password("This PDF statement is locked. What is its password?")
    assert not asked_for_file_password("Done, your reminder is set.")
    clean, kinds = hide("password is RAJE0101 and otp 482913", keep_password=True)
    assert "RAJE0101" in clean and kinds == ["one-time code"]
