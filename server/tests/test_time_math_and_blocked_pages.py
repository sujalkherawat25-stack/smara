"""15 Dec 2026, a real chat: clock sums done in the model's head were wrong (6:48-6:58 PM given as 7:15-7:50 PM), a 3:20 PM flight
was called 'landed yesterday' at 12:36 PM, and pages the cloud browser could not read (a site that turned it away, a fare PDF
with no text) left the agent quoting a copy site. No network: Tavily is faked."""
import asyncio
from types import SimpleNamespace

import pytest

from src.agent import calc, web
from src.box.tools import launch_options


@pytest.mark.parametrize("expr,want", [
    ("17:08 + 1h + 40min", "18:48 (6:48 PM)"),
    ("17:08 + 1h + 50 min", "18:58 (6:58 PM)"),
    ("4:32 PM + 1.5 hours", "18:02 (6:02 PM)"),
    ("23:30 + 45min", "00:15 (12:15 AM), +1 day"),
    ("9:00 AM - 30min", "08:30 (8:30 AM)"),
    ("18:00 - 17:08", "0 h 52 min"),
    ("1h 20min + 45min", "2 h 5 min"),
    ("2026-12-15 + 8 days", "Wed 23 Dec 2026"),
    ("2026-12-23 - 2026-12-15", "8 days"),
    ("2026-12-15 15:20 - 2026-12-15 12:36", "2 h 44 min"),
])
def test_clock_and_date_sums(expr, want):
    assert asyncio.run(calc.calculate(None, None, {"expression": expr}))["result"] == want


@pytest.mark.parametrize("expr", ["12+5", "84500*(1-2.5%)*(1+5%)", "Rs 310 + 50"])
def test_money_sums_are_untouched(expr):
    out = asyncio.run(calc.calculate(None, None, {"expression": expr}))
    assert "error" not in out and "to_2_decimals" in out


@pytest.mark.parametrize("expr", ["25:00 + 1h", "17:08 + 18:00", "13 PM + 5min"])
def test_nonsense_times_are_refused(expr):
    assert "error" in asyncio.run(calc.calculate(None, None, {"expression": expr}))


def _app(key="tv-test"):
    return SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace(tavily_api_key=key)))


def test_a_page_that_turned_the_browser_away_is_read_another_way(monkeypatch):
    seen = []

    async def extract(key, url, client=None):
        seen.append(url)
        return "Vayu Vajra KIA-8 fare chart ... Kadubisanahalli 360 ... " * 5
    monkeypatch.setattr(web, "tavily_extract", extract)
    args = {"action": "navigate", "url": "https://www.sbicard.com/en/personal/credit-cards.page"}
    blocked = {"url": args["url"], "title": "Access Denied", "text": "You don't have permission", "refused": True}
    out = asyncio.run(web.read_anyway(_app(), args, blocked))
    assert seen == [args["url"]] and out["via"] == "reader" and "360" in out["text"] and "read-only" in out["note"]


def test_a_pdf_with_no_text_is_read_another_way(monkeypatch):
    async def extract(key, url, client=None):
        return "KIA-8 Airport - Electronic City: stage fares ... " * 5
    monkeypatch.setattr(web, "tavily_extract", extract)
    args = {"action": "navigate", "url": "https://mybmtc.karnataka.gov.in/storage/pdf/kia8.pdf"}
    out = asyncio.run(web.read_anyway(_app(), args, {"url": args["url"], "title": "kia8.pdf", "text": ""}))
    assert out["via"] == "reader" and "stage fares" in out["text"]


def test_a_page_that_opened_fine_or_a_click_is_left_alone(monkeypatch):
    async def extract(key, url, client=None):
        raise AssertionError("not needed")
    monkeypatch.setattr(web, "tavily_extract", extract)
    ok = {"url": "https://example.com", "title": "Example", "text": "x" * 500}
    assert asyncio.run(web.read_anyway(_app(), {"action": "navigate", "url": "https://example.com"}, ok)) is ok
    click = {"url": "https://x.com", "refused": True}
    assert asyncio.run(web.read_anyway(_app(), {"action": "click", "ref": 3}, click)) is click
    assert asyncio.run(web.read_anyway(_app(""), {"action": "navigate", "url": "https://x.com"}, click)) is click   # no key


def test_the_cloud_browser_leaves_off_the_plain_automation_marks():
    opts = launch_options(False)
    assert "--disable-blink-features=AutomationControlled" in opts["args"] and "--enable-automation" in opts["ignore_default_args"]
