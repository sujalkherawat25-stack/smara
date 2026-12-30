"""Which browser steps Smara may take on its own, and which must ask the owner first.

Code decides this, never the model. ``browser_act`` runs a step only when this module finds nothing outward or secret
about it; otherwise the model is told to call ``browser_act_confirmed`` (which always shows the owner an approval card).
The same words are used for the owner's apps in ``native_computer.py`` (``CRITICAL``, ``luhn_card_like``).

Safety net behind this list: while ``browser_act`` runs, the browser aborts every request that is not a plain GET or HEAD
(see ``NativeBrowser.route``), so a step this list wrongly lets through still cannot send anything.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from . import smara_bridge as bridge
from .agent_audit import scrub
from .native_computer import CRITICAL, CRITICAL_HINDI, GOES_AHEAD, luhn_card_like, redact

# Things the engine's own secret test (OTP, PIN, card, UPI, Aadhaar, account number) does not name: a PAN or other tax
# or bank identifier, a bank code.
IDENTITY_WORDS = re.compile(r"(?<![a-z])pan(?![a-z])|permanent.?account|ifsc|(?<![a-z])iban(?![a-z])|bank.?(acc|no|num)|"
                            r"routing.?(no|num)|(?<![a-z])ssn(?![a-z])|social.?security")

# Boxes the owner types into: clicking or filling them is routine, so their names are not tested for "send", "email" and so on.
ENTRY_TYPES = {"", "text", "search", "email", "tel", "url", "number", "date", "time", "datetime-local", "month", "week", "range", "color"}
TOGGLE_TYPES = {"checkbox", "radio"}
# Controls whose own text is what was typed or chosen, so their name may change while they stay the same control.
ENTRY_ROLES = {"textbox", "searchbox", "combobox", "spinbutton", "slider", "checkbox", "radio", "switch"}


def host_of(url) -> str:
    return (urlsplit(str(url or "")).hostname or "this page").removeprefix("www.")


def site_of(host: str) -> str:
    """The part of a host that names the site (api.example.com and www.example.com are both example.com)."""
    labels = [part for part in str(host).lower().split(".") if part]
    if len(labels) < 3 or all(part.isdigit() for part in labels):
        return ".".join(labels)
    if len(labels[-1]) == 2 and labels[-2] in {"co", "com", "org", "net", "gov", "edu", "ac", "nic"}:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _words(text) -> str:
    """Split camelCase and separators so ``sendButton`` and ``btn-submit`` read as words."""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text or ""))
    return re.sub(r"[_\-./]+", " ", text)


def kind_of(facts: dict) -> str:
    """"entry" (a box to type in), "toggle" (tick box, radio, switch), "choice" (a list) or "control" (a button, link, tab or menu item)."""
    tag, kind, role = facts.get("tag", ""), facts.get("type", ""), facts.get("role", "")
    if tag == "select" or role in {"combobox", "listbox"} and tag != "button":
        return "choice"
    if tag == "textarea" or facts.get("editable") or role in {"textbox", "searchbox", "spinbutton", "slider"}:
        return "entry"
    if tag == "input" and kind in TOGGLE_TYPES or role in {"checkbox", "radio", "switch", "menuitemcheckbox", "menuitemradio"}:
        return "toggle"
    if tag == "input" and kind in ENTRY_TYPES:
        return "entry"
    return "control"


def sensitive(facts: dict) -> bool:
    """Password, one-time code, PIN, card, UPI, Aadhaar, PAN or bank field, or anything inside a payment or sign-in frame."""
    if facts.get("type") == "password" or bridge.secret_field(facts):
        return True
    words = " ".join(str(facts.get(key) or "") for key in ("name", "label", "ac"))
    return bool(IDENTITY_WORDS.search(words.lower()))


# Words of the app list (native_computer.CRITICAL) that on a web page name a harmless view setting or losing an unsaved draft, not
# an outward step: "format" there means formatting a disk, but a page's "Language & format" only changes how it shows (13 Dec 2026:
# a phone task stopped for the owner's tap on "Language & format"); "Discard" and "Close without saving" in Calendar or Docs drop
# a draft nobody has seen (13 Dec 2026: a Calendar job asked about "Discard").
PAGE_HARMLESS = re.compile(r"^(format|discard|close without saving|don't save|do not save)$", re.I)
DISK_WORDS = re.compile(r"\b(disk|drive|partition|volume|memory card|sd card|usb)\b", re.I)
# Commit words that matter on a web page but not in the app list: a click that stores or books something. "Save" in a signed-in
# web app is the step that makes an event, a draft or a setting real, so it names itself to the owner once.
WEB_COMMIT = re.compile(r"\b(save|update|apply|book|reserve|invite|subscribe|unsubscribe|donate|resend|register|enrol+|sign ?up)\b", re.I)
# "Apply" on a filter or a sort only changes what the page shows, so it runs like any other click (30 Dec 2026: "Apply filter" asked
# the owner). Should such a click store something after all, the browser still stops what the page sends (ManagedBrowser.route).
VIEW_ONLY = re.compile(r"\b(filters?|sort(ing)?|sort by|refine|price range)\b", re.I)


# Sites about tax, government filings, banks and payments, by address. There a button that says only "Proceed", "Yes" or "OK", or
# one with no name, asks too: it can be the step that files a return or pays.
FINANCE_HOST = re.compile(r"(^|\.)(gov|nic)\.in$|bank|(^|\.)(onlinesbi|razorpay|paytm|phonepe|cashfree|billdesk|payu|ccavenue|stripe|paypal|instamojo|"
                          r"tdscpc|traces|pay|payments|checkout|netbanking)\.", re.I)


def goes_ahead(label: str, facts: dict) -> bool:
    name = " ".join(str(label or facts.get("words") or "").split())
    return bool(GOES_AHEAD.match(name)) if name else True


def critical_label(label: str, facts: dict) -> str:
    """The first send/pay/delete/submit-like word on the control: its visible name, or (for a button) its title, name or id."""
    named = [label]
    named += [facts.get("words") or ""]
    for text in named:
        for found in CRITICAL.finditer(_words(text)):
            if PAGE_HARMLESS.match(found.group(0)) and not (found.group(0).lower() == "format" and DISK_WORDS.search(text)):
                continue
            return found.group(0)
        if (found := CRITICAL_HINDI.search(str(text))):
            return found.group(0)
        found = WEB_COMMIT.search(_words(text))
        if found and not (found.group(0).lower() == "apply" and VIEW_ONLY.search(_words(" ".join(map(str, named))))):
            return found.group(0)
    return ""


def refusal(action: str, value, label: str, facts: dict, host: str):
    """Why a step must not run on its own, as ``(code, plain words for the model)``, or None for a routine step.

    ``facts`` is what ``ManagedBrowser.inspect`` read from the element itself; ``label`` is its name as the owner sees it.
    """
    shown = scrub(redact(" ".join(str(label or "").split())))[:60] or "this control"
    kind, text = kind_of(facts), str(value or "")
    if facts.get("type") == "file":
        return "file", f"“{shown}” is a file chooser. Files go out only with browser_upload, which asks the owner."
    if facts.get("type") == "password":
        return "password", (f"“{shown}” is a password box. Smara never types passwords: use browser_login with the login the owner saved, "
                            "or browser_handoff so the owner signs in themselves.")
    typing = action in {"fill", "select"}
    if sensitive(facts):
        if typing:
            return "secret", (f"“{shown}” looks like a password, one-time code, PIN, card, UPI, Aadhaar, PAN or bank field. Smara never types into those: "
                              "for a code the owner gave use browser_fill_code, for a saved login use browser_login, otherwise browser_handoff so the owner does it.")
        return "secret", (f"“{shown}” looks like a password, one-time code, card, bank or ID field. Call browser_act_confirmed with the same arguments "
                          "so the owner is asked first.")
    if typing and luhn_card_like(text):
        return "card", ("The text looks like a payment card number. Call browser_act_confirmed with the same arguments so the owner sees it and is asked first; "
                        "never type a card number unless the owner gave it to you for this step.")
    if action == "fill" and re.search(r"[\r\n]", text):
        return "line_break", ("The text has a line break, and in a message box a line break can send it. Call browser_act_confirmed with the same arguments "
                              "so the owner sees the text and is asked first, or type one line at a time.")
    if facts.get("button") and facts.get("inForm") and facts.get("method") not in {"", "get"}:
        where = host_of(facts.get("formAction") or "") if facts.get("formAction") else host
        return "form", (f"“{shown}” belongs to a form that sends what was entered to {where} ({str(facts.get('method')).upper()}). "
                        "Call browser_act_confirmed with the same arguments so the owner is asked first.")
    if action in {"click", "check"} and kind == "control":
        word = critical_label(label, facts)
        if word:
            return "critical", (f"“{shown}” looks like a step that sends, pays, deletes, posts, confirms or submits something (“{word.lower()}”). "
                                "Call browser_act_confirmed with the same arguments so the owner is asked first.")
        if FINANCE_HOST.search(host or "") and goes_ahead(label, facts):
            return "critical", (f"“{shown}” is on a tax, government, bank or payment site, where such a button can file or pay. "
                                "Call browser_act_confirmed with the same arguments so the owner is asked first.")
    return None
