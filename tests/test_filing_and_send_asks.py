"""Steps that file, refund or send must ask the owner; everyday steps with similar words must not. Made-up windows only."""
import pytest

from smara.native_browser_policy import refusal
from smara.native_computer import critical_reason

FILES = ["File GSTR-3B with EVC", "FILE WITH DSC", "File NIL GSTR-1", "File Statement", "Proceed to File", "Proceed to e-Verify", "Generate IRN",
         "Cancel IRN", "Generate E-Way Bill", "Generate e-Invoice", "Create Challan", "Offset Liability", "Set-off credit", "Issue refund", "Refund customer",
         "Finalize", "e-Verify", "दाखिल करें", "रिफंड करें", "चालान बनाएं", "भुगतान करें"]
ORDINARY = ["File", "File Tab", "File name", "Refund policy", "View refunds", "Freeze Panes", "Proceed", "Yes", "OK", "Continue", "Next", "Generate summary",
            "Set off", "Challan list", "E-way bill report"]
GST = "Goods & Services Tax (GST) | Returns - Google Chrome"


def el(name="", kind="Button", index=0):
    return {"index": index, "type": kind, "name": name, "automation_id": "", "rel": [0, 0, 80, 30]}


def app_step(name, app="chrome.exe", title="My shop - Google Chrome", action="click", focused=None, **more):
    args = {"action": action, **({"element_index": 0} if action == "click" else {}), **more}
    return critical_reason(app, title, "", [el(name)], args, focused)


def web(label, host="shop.test", tag="button", words=""):
    facts = {"tag": tag, "type": "button" if tag == "button" else "", "role": "", "method": "", "formAction": "", "inForm": False, "ac": "", "name": "",
             "label": "", "frame": "", "framed": False, "editable": False, "button": False, "words": words}
    return refusal("click", None, label, facts, host)


@pytest.mark.parametrize("label", FILES)
def test_filing_and_refund_steps_ask_in_apps_and_on_pages(label):
    assert app_step(label) and web(label)[0] == "critical"


@pytest.mark.parametrize("label", ORDINARY)
def test_everyday_buttons_still_run_without_a_card(label):
    assert app_step(label) is None and app_step(label, app="excel.exe", title="Bank reconciliation.xlsx - Excel") is None
    assert web(label) is None


@pytest.mark.parametrize("label", ["Proceed", "PROCEED", "Yes", "OK", "Continue", "हाँ", "", "Yes, go ahead"])
def test_a_plain_go_ahead_asks_on_tax_and_bank_pages(label):
    assert app_step(label, title=GST) and app_step(label, title="State Bank - Net Banking - Microsoft Edge", app="msedge.exe")
    for host in ("return.gst.gov.in", "eportal.incometax.gov.in", "einvoice1.gst.gov.in", "retail.onlinesbi.sbi", "netbanking.somebank.com", "dashboard.razorpay.com"):
        assert web(label, host)[0] == "critical", host


def test_looking_around_a_tax_page_does_not_ask():
    for label in ("Search", "View", "Next page", "Returns Dashboard", "Download"):
        assert app_step(label, title=GST) is None and web(label, "return.gst.gov.in") is None


def test_yes_and_ok_ask_in_tally_and_a_blind_click_on_a_tax_page_asks():
    assert app_step("Yes", app="tallyprime.exe", title="TallyPrime")
    assert critical_reason("chrome.exe", GST, "", [], {"action": "click", "x": 5, "y": 5}, None)
    assert critical_reason("chrome.exe", GST, "", [], {"action": "press_key", "key": "enter"}, el("Proceed"))


@pytest.mark.parametrize("app, title, key, box, asks", [
    ("outlook.exe", "Quote - Message (HTML)", "ctrl+enter", "Message body", True),
    ("chrome.exe", "Inbox - Gmail - Google Chrome", "ctrl+enter", "Message Body", True),
    ("outlook.exe", "Quote - Message (HTML)", "enter", "Message body", False),       # a new line in a mail
    ("whatsapp.exe", "WhatsApp", "enter", "Anything", True),
    ("chrome.exe", "WhatsApp Web - Google Chrome", "enter", "", True),
    ("whatsapp.exe", "WhatsApp", "enter", "Search or start a new chat", False),
    ("chrome.exe", "WhatsApp Web - Google Chrome", "enter", "Address and search bar", False),
    ("excel.exe", "Sales.xlsx - Excel", "ctrl+enter", "A1", False),
    ("notepad.exe", "notes - Notepad", "enter", "Text editor", False),
])
def test_keys_that_send(app, title, key, box, asks):
    found = critical_reason(app, title, "", [], {"action": "press_key", "key": key}, el(box, "Edit"))
    assert bool(found) is asks, found


def test_a_line_break_sends_in_a_chat_program_only():
    typed = {"action": "type_text", "text": "Namaste\nyour bill is ready"}
    assert critical_reason("telegram.exe", "Telegram", "", [], typed, el("Box", "Edit"))
    assert critical_reason("winword.exe", "Letter - Word", "", [], typed, el("Page 1", "Document")) is None
    assert critical_reason("telegram.exe", "Telegram", "", [], {"action": "type_text", "text": "Namaste"}, el("Box", "Edit")) is None
