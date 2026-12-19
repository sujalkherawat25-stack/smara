"""One-time codes (OTP): the owner is asked for one, gives it, and it is typed in. That is one question, not four cards.

19 Dec 2026, a pizza from the phone: the PC could not ask for the code at all (the engine's question tool was off), the code
the owner typed in the chat went nowhere, and the next task waited behind a card for typing that old code. So:

- the question tool is on (native_runtime), and the question reaches the owner's chat (native_hosted);
- a code the owner just gave as the answer to such a question is typed without a second card, on a sign-in page only;
- pressing "Send OTP" on a sign-in page needs no card either: the code goes to the owner's phone, and nothing happens with it
  unless they hand it over.

Anything about money keeps its card: a code on a payment or bank page approves a payment, so it always asks. Codes are held in
this process's memory for a few minutes and are never written down."""
from __future__ import annotations

import re
import time

QUESTION = "item/tool/requestUserInput"
CODE_WORDS = re.compile(r"\b(otp|one[- ]time|(?:verification|security|login|sign[- ]?in|sms|\d[- ]?digit) (?:code|pin)|passcode|code|pin)\b", re.I)
OTHER_CODES = re.compile(r"\b(coupon|promo\w*|discount|offer|voucher|referral|postal|area|source|qr|bar|hsn|gst\w*|product|item)[- ]?(?:code|pin)s?\b|"
                         r"\bpin ?codes?\b", re.I)
MONEY = re.compile(r"pay(?!load)|bank|\bupi\b|\bcards?\b|checkout|transfer|transaction|wallet|\bemi\b|refund|aadhaar|uidai|e-?sign|razorpay|"
                   r"paytm|phonepe|\b3ds?\b|\bacs\b|₹|\brs\.? ?\d", re.I)
SEND_CODE = re.compile(r"(?:re-?send|send|get|request|generate)(?: me)?(?: an?| the| my)?(?: new)? (?:otp|one[- ]time (?:password|code|pin)|verification code|"
                       r"login code|sign[- ]?in code)(?: (?:again|via sms|by sms|on sms|on mobile|to mobile|on whatsapp))?", re.I)
SIGN_IN = re.compile(r"(?:(?:log|sign)[ -]?in|verify|continue|next|submit|proceed)(?: (?:the )?(?:otp|code)| (?:and|&) (?:continue|proceed|log ?in|sign ?in))?", re.I)
FRESH_S, USES = 600, 3        # a step may have to be repeated on a fresh look at the page


def asks_for_code(text: str) -> bool:
    """Whether a question is for a one-time code (not a coupon code or a postal PIN code)."""
    return bool(CODE_WORDS.search(OTHER_CODES.sub(" ", str(text or ""))))


def _page(args: dict) -> tuple[dict, str]:
    from .native_views import load
    view = load(args.get("observation_id"))
    return view, " ".join(str(view.get(key) or "") for key in ("url", "title"))


def _name(view: dict, ref) -> str:
    found = (view.get("elements") or {}).get(str(ref or "").strip().strip("[]"))
    return " ".join(str(found[1] or "").split()) if found else ""


def _sign_in_page(view: dict, where: str) -> bool:
    names = " ".join(str(e[1] or "") for e in (view.get("elements") or {}).values() if isinstance(e, (list, tuple)) and len(e) > 1)
    return bool(view.get("url")) and not MONEY.search(where) and not re.search(r"\bpay\b|pay now|₹", names, re.I)


def requests_code(args: dict) -> bool:
    """A click on a sign-in page's own "Send OTP" button."""
    if not isinstance(args, dict) or args.get("action") != "click":
        return False
    view, where = _page(args)
    return _sign_in_page(view, where) and bool(SEND_CODE.fullmatch(_name(view, args.get("ref"))))


CONTACT_BOX = re.compile(r"mobile|phone|e-?mail|contact ?(?:no|number)", re.I)
CONTACT = re.compile(r"(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}|[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def fills_contact(args: dict) -> bool:
    """Typing a mobile number or an email address into the box for it on a site's own sign-in page. It signs nobody in by itself."""
    if not isinstance(args, dict) or args.get("action") != "fill" or not CONTACT.fullmatch(str(args.get("value") or "").strip()):
        return False
    view, where = _page(args)
    return (_sign_in_page(view, where) and bool(re.search(r"log-?in|sign-?in|/auth|/otp", str(view.get("url") or "").split("?")[0], re.I))
            and bool(CONTACT_BOX.search(_name(view, args.get("ref")))))


class GivenCodes:
    """The codes the owner gave in this session, from the questions the engine asked and the answers that went back."""

    def __init__(self):
        self.asked, self.codes = {}, {}

    def question(self, message: dict) -> None:
        if message.get("method") != QUESTION or message.get("id") is None:
            return
        found = [q for q in ((message.get("params") or {}).get("questions") or []) if isinstance(q, dict)]
        text = " ".join(str(q.get(key) or "") for q in found for key in ("header", "question"))
        if len(found) == 1 and asks_for_code(text):
            self.asked[str(message["id"])] = bool(MONEY.search(text))

    def answer(self, message: dict) -> None:
        about_money = self.asked.pop(str(message.get("id")), None) if "method" not in message else None
        if about_money is not False:
            return
        answers = ((message.get("result") or {}).get("answers") or {}).values()
        for value in (str(v).strip() for a in answers if isinstance(a, dict) for v in a.get("answers") or []):
            if re.fullmatch(r"(?=.*\d)[0-9A-Za-z]{4,10}", value):
                self.codes[value] = [time.monotonic(), USES]

    def allows(self, args: dict) -> bool:
        """This exact code was just given by the owner, for a sign-in page, and the button it presses only signs in."""
        kept = self.codes.get(str((args or {}).get("code") or "").strip())
        if not kept or time.monotonic() - kept[0] > FRESH_S or kept[1] < 1:
            return False
        view, where = _page(args)
        if not _sign_in_page(view, where) or args.get("submit_ref") and not SIGN_IN.fullmatch(_name(view, args["submit_ref"])):
            return False
        kept[1] -= 1
        return True
