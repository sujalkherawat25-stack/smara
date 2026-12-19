"""Smara's public home and policy pages: the way in, the files they load, and promises that must stay true."""
import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ingest import legal, site_pages

NUMBER = "919000000001"                                        # made up: the real number only comes from the server's settings
PAGES = ("/", "/privacy", "/terms", "/data-deletion")


def client(**settings) -> TestClient:
    app = FastAPI()
    app.include_router(legal.router)
    if settings:
        app.state.settings = SimpleNamespace(**settings)
    return TestClient(app)


def test_the_button_opens_smaras_whatsapp_chat_and_says_it_is_invite_only():
    page = client(smara_wa_number=NUMBER, signup_mode="invite").get("/").text
    assert page.count(f'href="https://wa.me/{NUMBER}?text=Hi"') == 3          # top bar, first screen, last section
    assert f'data-copy="https://wa.me/{NUMBER}?text=Hi"' in page
    assert "waitlist" in page and "start right away" not in page


def test_open_sign_up_does_not_mention_a_waitlist():
    page = client(smara_wa_number=NUMBER, signup_mode="open").get("/").text
    assert "start right away" in page and "waitlist" not in page


def test_without_a_number_the_page_offers_email_and_no_whatsapp_link():
    page = client().get("/").text
    assert "wa.me" not in page and "data-copy" not in page and "Ask for early access" in page


def test_anything_but_digits_in_the_number_setting_is_never_put_into_the_page():
    page = client(smara_wa_number='1"><script>alert(1)</script>').get("/").text
    assert "alert(1)" not in page and "wa.me" not in page


@pytest.mark.parametrize("path", PAGES)
def test_every_page_loads_only_its_own_files_with_relative_addresses(path):
    page = client(smara_wa_number=NUMBER).get(path).text
    assert "__" not in page                                                   # no template mark left behind
    loaded = re.findall(r'<(?:script|img)[^>]*\ssrc="([^"]+)"', page) + re.findall(r'<link rel="(?:stylesheet|icon)" href="([^"]+)"', page)
    assert loaded and all(address.startswith("site/") for address in loaded), loaded
    assert "<script>" not in page


def test_the_page_files_are_served_and_nothing_else():
    web = client()
    for name, kind in site_pages.FILES.items():
        reply = web.get(f"/site/{name}")
        assert reply.status_code == 200 and reply.headers["content-type"].startswith(kind.split(";")[0]) and reply.content
    for name in ("home.html", "..%2Fconfig.py", "%2E%2E%2Fingest%2Flegal.py", "nothing.js"):
        assert web.get(f"/site/{name}").status_code == 404, name


def test_the_home_page_does_not_promise_what_not_everyone_has():
    page = client(smara_wa_number=NUMBER).get("/").text
    assert "private testing" not in page.lower() and "apps.microsoft.com/detail/9NB88VLQKHGL" in page    # in the Store since 16 Dec 2026
    assert "never asks for bank passwords, card numbers, UPI PINs or OTPs" not in page   # a PC job may ask for a one-time code
    assert "send it from your own WhatsApp" in page                           # approved reminders go from the owner's number


def test_the_privacy_page_says_what_happens_with_the_pc_and_these_web_pages():
    page = " ".join(client().get("/privacy").text.split())
    for words in ("one-time code", "through Smara for Windows", "no cookies", "restored for 30 days", "does not sign in to your accounts",
                  "never store bank passwords"):
        assert words in page, words
