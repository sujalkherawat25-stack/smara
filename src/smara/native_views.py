"""What the latest look at a window or page showed, so an approval card can say what the owner is allowing.

The runtime asks the owner BEFORE a tool runs and tells the app only the tool's name and its arguments (an element
number). The card then read "Allow the smara_computer MCP server to run tool computer_act_confirmed?", which nobody can
judge. The computer and browser tools keep their latest views here, on this PC, and the card is worded from them: the
button or box, the app or site, and why it asks. The words come from what was on screen, never from the model."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import PureWindowsPath
from urllib.parse import urlsplit

from .native_profiles import read_object, state_path, write_object

KEEP = 400                      # views kept (newest first); a long job looks at hundreds of pages
KEEP_SECONDS = 6 * 3600         # and none older than this
IDENTITY = re.compile(r"[A-Za-z0-9_-]{6,80}")
APP_NAMES = {"brave.exe": "Brave", "chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox",
             "excel.exe": "Excel", "winword.exe": "Word", "explorer.exe": "File Explorer", "notepad.exe": "Notepad",
             "tally.exe": "Tally", "tallyprime.exe": "TallyPrime", "powerpnt.exe": "PowerPoint", "whatsapp.exe": "WhatsApp"}
KINDS = {"button": "button", "splitbutton": "button", "hyperlink": "link", "link": "link", "edit": "box", "textbox": "box",
         "searchbox": "search box", "combobox": "list", "checkbox": "tick box", "radiobutton": "option", "radio": "option",
         "tabitem": "tab", "tab": "tab", "menuitem": "menu item", "listitem": "item", "picturetext": "text", "option": "option", "document": "page"}
DESCRIBED = {"smara_computer", "smara_browser", "smara_readers", "smara_crm", "smara_odoo", "smara_export", "smara_books", "smara_team"}
CARRIES = "Smara put this address together itself after reading something on this PC, so it may hold your own text. The site will see all of it."


def folder():
    return state_path().parent / "approval-views"


def save(identity, view: dict) -> None:
    if not isinstance(identity, str) or not IDENTITY.fullmatch(identity):
        return
    try:
        write_object(folder() / (identity + ".json"), view)
        files = sorted(folder().glob("*.json"), key=lambda p: p.stat().st_mtime)
        cutoff = time.time() - KEEP_SECONDS
        for old in files[:-KEEP] + [item for item in files[-KEEP:] if item.stat().st_mtime < cutoff]:
            old.unlink(missing_ok=True)
    except OSError:
        pass                     # without it the card is only less specific; the step itself must not fail


def load(identity) -> dict:
    if not isinstance(identity, str) or not IDENTITY.fullmatch(identity):
        return {}
    try:
        return read_object(folder() / (identity + ".json"))
    except (OSError, RuntimeError):
        return {}


def _words(text, limit=120) -> str:
    return " ".join(str(text or "").split())[:limit]


def _thing(kind: str, name: str) -> str:
    noun = KINDS.get(str(kind).lower(), "control")
    return f"the “{_words(name, 80)}” {noun}" if _words(name) else f"a {noun} with no name"


def _computer(tool: str, args: dict) -> str:
    if tool == "computer_request_access":
        # Seen on the phone as 'Allow the smara_computer MCP server to run tool "computer_request_access"?'
        from .computer_control import never_controlled
        apps = [APP_NAMES.get(str(a).lower().removesuffix(".exe") + ".exe", str(a).title()) for a in (args.get("apps") or [])
                if str(a).strip() and not never_controlled(a)][:6]
        try:
            minutes = max(5, min(120, int(args.get("minutes") or 30)))
        except (TypeError, ValueError):
            minutes = 30
        line = f"Let Smara use {', '.join(_words(a, 40) for a in apps) if apps else 'your apps'} on your PC for {minutes} minutes."
        return line + (f"\nWhy: {_words(args.get('reason'), 300)}" if args.get("reason") else "")
    if tool not in {"computer_act", "computer_act_confirmed"}:
        return ""
    view = load(args.get("observation_id"))
    if not view:
        return ""
    from .native_computer import critical_reason, target_element
    elements, focused = view.get("elements") or [], view.get("focused")
    app = str(view.get("app") or "")
    where = f"in {APP_NAMES.get(app, app.removesuffix('.exe').title() or 'an app')}, window “{_words(view.get('title'))}”"
    action = str(args.get("action") or "")
    try:
        target = target_element(elements, args)
        why = critical_reason(app, view.get("title"), view.get("blob"), elements, args, focused, view.get("file_window"))
    except (KeyError, TypeError, ValueError):
        return ""
    on = _thing(target["type"], target.get("name")) if target else \
        f"the point ({args.get('x')}, {args.get('y')}), where Smara sees no named control" if "x" in args else ""
    focus = f" (now on {_thing(focused['type'], focused.get('name'))})" if focused else ""
    if action in {"click", "double_click", "right_click"}:
        lines = [f"{ {'click': 'Click', 'double_click': 'Double-click', 'right_click': 'Right-click'}[action]} {on or 'a control'} {where}."]
    elif action == "press_key":
        lines = [f"Press {_words(args.get('key'), 40)} {where}{focus}."]
    elif action in {"type_text", "set_value"}:
        text = str(args.get("text") if action == "type_text" else args.get("value") or "")
        hidden = (target or focused or {}).get("sensitive")
        lines = [f"Type “{'(hidden)' if hidden else text[:400]}” into {on or 'the box in use'} {where}."]
    else:
        lines = [f"{action.replace('_', ' ').capitalize()} {where}."]
    if why:
        lines.append(f"Why it asks: this {why}.")
    if view.get("file_window") == "open":
        named = next((e.get("value") for e in elements if e.get("type") == "Edit" and e.get("value")
                      and re.match(r"(?i)file ?name:?$", str(e.get("name") or ""))), "")
        if named:
            lines.append(f"File name box shows: {_words(named, 200)}")
    return "\n".join(lines)


def _without_view(tool: str, args: dict) -> str:
    """The page this step was aimed at is no longer on file: say what the step does, in plain words, never the tool's name.
    The text being typed is NOT repeated: without the page there is no way to know the box is not a secret one."""
    action = str(args.get("action") or "")
    ref = _words(args.get("ref"), 12)
    thing = f"control number {ref} on a web page" if ref else "a control on a web page"
    if tool in {"browser_act", "browser_act_confirmed"}:
        if action == "fill":
            return f"Type text into {thing} in Smara's browser. Smara can no longer show which box it was; if you are unsure, say No."
        if action == "select":
            return f"Choose an option in {thing} in Smara's browser. Smara can no longer show which one it was; if you are unsure, say No."
        return f"{'Tick' if action == 'check' else 'Click'} {thing} in Smara's browser. Smara can no longer show which page it was; if you are unsure, say No."
    return ""


def _browser(tool: str, args: dict) -> str:
    if tool == "browser_open":
        return f"Open {_words(args.get('url'), 300)} in Smara's browser."
    view = load(args.get("observation_id"))
    if not view:
        return _without_view(tool, args)
    url = urlsplit(str(view.get("url") or ""))
    where = f"on {(url.hostname or 'this page').removeprefix('www.')}" + (f" (“{_words(view.get('title'), 80)}”)" if view.get("title") else "")

    def named(ref):
        found = (view.get("elements") or {}).get(str(ref or "").strip().strip("[]"))
        return _thing(found[0], found[1]) if found else "a control Smara cannot name"

    if tool in {"browser_act", "browser_act_confirmed"}:
        action, value = str(args.get("action") or ""), str(args.get("value") or "")
        if action == "fill":
            return f"Type “{value[:400]}” into {named(args.get('ref'))} {where}."
        if action == "select":
            return f"Choose “{_words(value)}” in {named(args.get('ref'))} {where}."
        return f"{'Tick' if action == 'check' else 'Click'} {named(args.get('ref'))} {where}."
    if tool == "browser_login":
        return f"Sign in {where} with the login you saved for this site. Smara never sees the password."
    if tool == "browser_fill_code":
        pressed = f", then press {named(args.get('submit_ref'))}" if args.get("submit_ref") else ""
        ending = str(args.get("code") or "").strip()[-2:]             # the card is kept in the chat: never the whole code
        return (f"Type the code ending in {ending} into {named(args.get('ref'))}{pressed}, {where}. If that is an old code, or you "
                "already typed it yourself, say No and Smara looks at the page again.")
    if tool == "browser_upload":
        return f"SEND the file “{_words(args.get('path'), 200)}” to {where.removeprefix('on ')}, into {named(args.get('ref'))}."
    if tool == "browser_download":
        return f"Download a file {where} by clicking {named(args.get('ref'))}."
    return ""


def describe(server: str, tool: str, arguments) -> str:
    """The approval in plain words, or "" when there is nothing better than the engine's own text."""
    if server not in DESCRIBED or not isinstance(arguments, dict):
        return ""
    if tool in {"fetch_url", "browser_open", "computer_open_url"}:
        return f"Open this web address? {_words(arguments.get('url'), 900)}\n{CARRIES}"
    if server == "smara_readers":
        return ""
    if server == "smara_crm":
        return _client_desk(tool, arguments)[:2400]
    if server == "smara_odoo":
        return _odoo(tool, arguments)[:2400]
    if server == "smara_export":
        return _export_desk(tool, arguments)[:1600]
    if server == "smara_books":
        from .native_books import card
        return card(tool, arguments)[:2400]
    if server == "smara_team":
        return _skill_routine_card(tool, arguments)[:4000]
    return (_computer if server == "smara_computer" else _browser)(tool, arguments)[:1200]


def _skill_routine_card(tool: str, args: dict) -> str:
    """A skill's routine card exactly as code made and keeps it, never the model's own text."""
    if tool != "skill_routine_approve":
        return ""
    try:
        from .native_mandates import MandateStore
        from .native_skills import find, slug
        from .native_team import _find, _settings
        agent = _find(_settings(), args.get("employee"))
        found = MandateStore().for_skill(agent["id"], slug(find(agent["id"], args.get("name"))["name"]))
        if found is None or str(args.get("card_hash") or "") != found["card_hash"]:
            return "This routine changed after its card was made, or there is none. Say No and ask to see the new card."
        return found["card"]
    except (OSError, ValueError, KeyError, RuntimeError):
        return ""


def _client_desk(tool: str, args: dict) -> str:
    """A client desk step in the owner's words, from the client book and the saved routine, never from the model's own text:
    the exact message and the address it goes to, or the routine's card exactly as it will be kept."""
    try:
        if tool == "routine_approve":
            from .native_routines import RoutineStore
            routine = RoutineStore().get(str(args.get("routine_id") or ""))
            if str(args.get("card_hash") or "") != routine["card_hash"]:
                return "This routine changed after its card was made. Say No and ask to see the new card."
            return routine["card"]
        from .crm_store import CrmStore
        store = CrmStore()
        if tool in ("crm_send", "crm_contact") and not store.exists(str(args.get("client") or "")):
            # A card is never blank: one for a client the book does not have says so (the step then fails and changes nothing).
            return (f"There is no client {_words(args.get('client'), 60)} in the client book, so nothing can be sent or changed. "
                    "Saying yes does nothing.")
        if tool == "crm_send":
            from .crm_desk import chat_send, compose, once_note
            message = compose(store, str(args.get("template") or ""), str(args.get("client") or ""), channel=str(args.get("channel") or ""))
            if message is None:
                return "Nothing to send to this client with that message today, or the client has no address. Saying yes sends nothing."
            earlier = chat_send(store, message, str(args.get("template") or ""))[1]
            if earlier:
                return once_note(earlier, message["client"]["name"]) + " Saying yes sends nothing."
            how = "Email from your Gmail" if message["channel"] == "email" else "WhatsApp (you get a link and press send yourself)"
            trust = "" if message["contact"]["verified"] else ("\nThis address came from a message, not from your own list. Saying yes also "
                                                              "trusts it for later messages.")
            subject = f"Subject: {message['subject']}\n" if message["channel"] == "email" else ""
            attached = ""
            if message.get("attachment"):
                name = _words(re.split(r"[\\/]", message["attachment"])[-1], 80)
                attached = (f"\nAttached: {name}" if message["channel"] == "email"
                            else f"\nA WhatsApp link cannot carry {name}: attach it yourself.")
            return f"{how} to {message['client']['name']} at {message['recipient']}:{trust}\n\n{subject}{message['text']}{attached}"
        if tool == "crm_payment":
            bill = store.invoice(str(args.get("number") or ""))
            if bill is None:
                return "There is no such bill in the client book. Saying yes records nothing."
            from .crm_templates import rupees
            client = store.client(bill["client_id"])
            left = max(0.0, bill["amount"] - bill["paid"])
            received = args.get("received")
            figure = rupees(float(received)) if isinstance(received, (int, float)) and not isinstance(received, bool) else _words(received, 20)
            how = f"\nHow: {_words(args.get('note'), 200)}" if args.get("note") else ""
            return (f"Record {figure} received from {client['name']} against bill {bill['number']} ({rupees(bill['amount'])}, "
                    f"{rupees(left)} still due).{how}\nWhen a bill is fully paid, the client is not reminded about it any more. "
                    "Say yes only if the money really came in.")
        if tool == "crm_contact":
            client = store.client(str(args.get("client") or ""))
            return (f"Change {client['name']}'s {'mobile' if args.get('field') == 'phone' else 'email'} to {_words(args.get('value'), 120)}. "
                    "Messages to this client then go there.")
        if tool == "crm_import":
            return (f"Read {'leads' if args.get('kind') == 'lead' else 'clients'} from {_words(args.get('path'), 200)} into the client book. "
                    "Anyone already in the book is matched, not added twice; a detail that differs is kept for you to check, not written over.")
        if tool == "crm_merge":
            keep, other = (store.client(str(args.get(k) or "")) for k in ("keep", "other"))
            show = lambda c: ", ".join(filter(None, [c["name"], c["city"], *[x["phone"] or x["email"] for x in c["contacts"][:2]]]))  # noqa: E731
            return (f"Merge two records into one:\nKeep: {show(keep)}\nMerge into it: {show(other)}\nContacts, deals, bills and history "
                    "move to the kept record and the other is closed. Nothing is deleted.")
        if tool == "crm_due_date":
            return (f"Set the due date of {_words(args.get('form'), 40)} for {_words(args.get('period'), 40)} to {_words(args.get('due'), 20)} "
                    f"for every client.{' Source: ' + _words(args.get('note'), 200) if args.get('note') else ''}")
        if tool == "crm_settings":
            names = {"firm_name": "Business name", "pay_line": "Payment line in fee reminders", "watch_folder": "Folder to watch for client files",
                     "lead_sheets": "Lead sheets to read", "check_at": "Time of the daily check", "stale_lead_days": "Days before a lead is followed up",
                     "fee_after_days": "Days after the due date before a fee reminder", "form_from": "Your website form's emails come from"}
            lines = [f"{names[k]}: {_words(', '.join(map(str, v)) if isinstance(v, list) else v, 200)}" for k, v in args.items() if k in names and v not in (None, "")]
            if args.get("read_email") is True:
                lines.append("Read new email: Smara reads the mail that reaches your Gmail from now on, to find enquiries and replies. Old mail "
                             "is not read. Messages from leads and clients are saved on this PC.")
            elif args.get("read_email") is False:
                lines.append("Stop reading new email.")
            if args.get("auto_plans") is not None:
                lines.append("Follow-up plans start by themselves: " + ("yes. Each message still needs your OK or a routine you approved."
                                                                          if args["auto_plans"] else "no."))
            return "Change the client desk's settings:\n" + "\n".join(lines) if lines else ""
    except (OSError, ValueError, KeyError, RuntimeError):
        return ""
    return ""


ODOO_KIND = {"quote": "quotation", "purchase_order": "purchase order", "invoice": "invoice", "bill": "vendor bill", "credit_note": "credit note"}


EXPORT_LABELS = {"legal_name": "Name", "address": "Address", "gstin": "GSTIN", "sac": "SAC", "gst_rate": "GST rate", "lut_arn": "LUT ARN",
                 "lut_fy": "LUT year", "invoice_prefix": "Invoice numbers start", "purpose_code": "Purpose code", "bank_details": "Bank details on invoices",
                 "iec": "IEC", "ad_bank": "AD bank", "advance_tax_paid": "Advance tax paid this year"}


def _export_desk(tool: str, args: dict) -> str:
    """Saving the owner's details, a payment no bank document shows, a match or cancelling an invoice, in their words, from the
    arguments exactly as they will be kept (a match also from the desk: what the payment is and what it settles now)."""
    if tool == "export_setup":
        lines = [f"{label}: {_words(args.get(key), 200)}" for key, label in EXPORT_LABELS.items() if args.get(key) not in (None, "")]
        return ("Save these details on your export desk? They go on every export invoice from now on.\n" + "\n".join(lines)) if lines else ""
    if tool == "export_payment_no_document":
        from .export_core import no_document_card
        return no_document_card(args)
    if tool == "export_match":
        from .export_core import match_card
        from .native_export import Desk
        invoices = [str(n) for n in args.get("invoices") or []] if isinstance(args.get("invoices"), list) else []
        key = str(args.get("payment_id") or "").strip().lower()
        try:
            desk = Desk()
            with desk.connect() as db:
                receipts = desk.load(db)[2]
        except Exception:  # noqa: BLE001  no desk yet: the card stays general
            receipts = []
        payment = next((r for r in receipts if key and (r["id"] == key or key in (r.get("fira_no", "").lower(), r.get("bank_ref", "").lower()))), None)
        return match_card(invoices, payment, key)
    if tool == "export_cancel":
        return (f"Cancel export invoice {_words(args.get('number'), 20)}? Its number stays used and shows as cancelled in GSTR-1. "
                "Make a new invoice if the work is to be billed again.")
    return ""


def _odoo(tool: str, args: dict) -> str:
    """An Odoo step in the owner's words. The figures are the ones Smara read; native_odoo refuses the step if Odoo shows others."""
    try:
        from .business.odoo import rupees2
        money = lambda value: rupees2(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else _words(value, 20)  # noqa: E731
        kind = ODOO_KIND.get(str(args.get("kind") or ""), _words(args.get("kind"), 30))
        check = "Smara checks that Odoo still shows these figures first; if not, nothing is done."
        if tool == "odoo_routine_approve":
            from .native_routines import RoutineStore
            routine = RoutineStore().get(str(args.get("routine_id") or ""))
            if str(args.get("card_hash") or "") != routine["card_hash"]:
                return "This routine changed after its card was made. Say No and ask to see the new card."
            return routine["card"]
        if tool == "odoo_confirm":
            after = ("It becomes a sales order." if args.get("kind") == "quote" else "The vendor is not sent anything; you send it from Odoo.")
            return (f"Confirm {kind} {_words(args.get('number'), 40)} in your Odoo, {money(args.get('total'))} with GST. {after} "
                    f"Nobody is e-mailed.\n{check}")
        if tool == "odoo_post":
            return (f"Post the draft {kind} for {_words(args.get('party'), 120)}, {money(args.get('total'))} with GST, in your Odoo. It becomes "
                    f"final in your books and counts for GST. No e-invoice is made and nobody is e-mailed.\n{check}")
        if tool == "odoo_register_payment":
            way = "received from the customer" if args.get("kind") == "invoice" else "paid to the vendor"
            ref = f", reference {_words(args.get('reference'), 80)}" if args.get("reference") else ""
            return (f"Record in your Odoo {money(args.get('amount'))} {way} against {kind} {_words(args.get('number'), 40)}, on "
                    f"{_words(args.get('date'), 12)} by {_words(args.get('method'), 10)}{ref}. This only writes it in Odoo's books; no money "
                    f"moves. Say yes only if the money really {'came in' if args.get('kind') == 'invoice' else 'went out'}.\n{check}")
        if tool == "odoo_cancel":
            return f"Cancel the draft {kind} {_words(args.get('number'), 40)} that Smara made in your Odoo. Nothing is deleted."
        lines = len(args.get("lines") or [])
        drafts = {
            "odoo_draft_quote": f"Save a DRAFT quotation in your Odoo ({lines} line(s), Odoo's prices). It is not sent or confirmed.",
            "odoo_draft_invoice": f"Save a DRAFT invoice in your Odoo ({lines} line(s), Odoo's prices). It is not posted or sent.",
            "odoo_draft_bill": (f"Save a DRAFT vendor bill {_words(args.get('bill_number'), 60)} of {money(args.get('bill_total'))} in your Odoo, "
                                f"from {_words(args.get('source_file'), 200)}. It is not posted or paid."),
            "odoo_draft_purchase": ("Save DRAFT purchase orders in your Odoo for everything below its reorder level, one per vendor. Nothing is "
                                    "confirmed or sent to vendors." if args.get("reorder") else
                                    f"Save a DRAFT purchase order in your Odoo ({lines} line(s), the vendor's price). It is not confirmed or sent."),
            "odoo_save_contact": f"Add {_words(args.get('name'), 120)} as a {_words(args.get('role'), 20)} in your Odoo (if not there already).",
            "odoo_save_lead": ("Change the lead in your Odoo (stage, value, priority or deadline)." if args.get("id") else
                               f"Add the lead \u201c{_words(args.get('title'), 120)}\u201d in your Odoo."),
            "odoo_note": f"Add an internal note to a {_words(args.get('kind'), 20)} in your Odoo (nobody is e-mailed): {_words(args.get('text'), 300)}",
        }
        return drafts.get(tool, "")
    except (OSError, ValueError, KeyError, RuntimeError):
        return ""


def summarised(params: dict) -> dict:
    """The request's parameters with the plain-words summary added, written at the moment the step asks (the page is on file then)."""
    try:
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        text = describe(str(params.get("serverName") or ""), tool_of(params), meta.get("tool_params") or {})
        if not text:
            return params
        return {**params, "_meta": {**{k: v for k, v in meta.items() if k != "smara_summary"}, "smara_summary": text}}
    except Exception:  # noqa: BLE001 - a wording problem must never lose an approval request
        return params


def tool_of(params: dict) -> str:
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    if meta.get("tool_name"):
        return str(meta["tool_name"])
    found = re.search(r'tool "([\w.-]+)"', str(params.get("message") or ""))
    return found.group(1) if found else ""


class ChangedFiles:
    """What each edit is about to change. The engine's approval names only the edit's id, so the card said "Change files in this
    project?" and nothing else (29 Dec 2026: an owner said no to two such cards and stopped the job)."""

    def __init__(self):
        self.items: dict[str, list] = {}

    def add(self, message: dict) -> bool:
        """Call for every message from the engine. True when the files were added to an approval request."""
        method, params = message.get("method"), message.get("params")
        if not isinstance(params, dict):
            return False
        if method == "item/started":
            item = params.get("item")
            if isinstance(item, dict) and item.get("type") == "fileChange":
                rows = [{"path": str(change["path"])[:400], "kind": str((change.get("kind") or {}).get("type") or "update")}
                        for change in item.get("changes") or [] if isinstance(change, dict) and change.get("path")]
                self.items[str(item.get("id"))] = rows[:40]
                while len(self.items) > 50:
                    self.items.pop(next(iter(self.items)))
            return False
        if method != "item/fileChange/requestApproval":
            return False
        params.pop("smara_files", None)                        # only ever written here
        rows = self.items.get(str(params.get("itemId")))
        if rows:
            # The engine's "add" also replaces a file that is already there; the card must not call that one new.
            params["smara_files"] = [{**row, "kind": "update"} if row["kind"] == "add" and os.path.isabs(row["path"])
                                     and os.path.exists(row["path"]) else row for row in rows]
        return bool(rows)


def files_line(rows) -> str:
    """"new plan.md, change reel.html, DELETE old.txt and 2 more" for the files an edit is about to change; "" when not known."""
    if not isinstance(rows, list):
        return ""
    verbs = {"add": "new", "delete": "DELETE"}
    named = sorted((row for row in rows if isinstance(row, dict) and row.get("path")), key=lambda row: row.get("kind") != "delete")
    parts = [f"{verbs.get(row.get('kind'), 'change')} {_words(PureWindowsPath(str(row['path'])).name, 80)}" for row in named[:5]]
    return ", ".join(parts) + (f" and {len(named) - 5} more" if len(named) > 5 else "")


def looks_only(server: str, tool: str) -> bool:
    """A step that only looks: opening or reading a page, or asking to see the owner's apps. The owner's Look only mode still
    shows its card (a page that could carry the owner's text, the owner's screen); the tools themselves refuse every click,
    keypress and typed word in that mode (native_browser, native_computer)."""
    from .native_addresses import OPENS_A_PAGE
    return (server, tool) in OPENS_A_PAGE or (server, tool) == ("smara_computer", "computer_request_access")


def add_summary(message: dict, line: str) -> str:
    """The engine's approval request with our plain-words summary, and whether it only looks, added; any other line comes back
    untouched."""
    if message.get("method") != "mcpServer/elicitation/request":
        return line
    try:
        params = message["params"]
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        meta.pop("smara_summary", None); meta.pop("smara_looks", None)        # only ever written here
        server, tool = str(params.get("serverName") or ""), tool_of(params)
        text = describe(server, tool, meta.get("tool_params") or {})
        looks = looks_only(server, tool)
        if not text and not looks:
            return line
        params["_meta"] = {**meta, **({"smara_summary": text} if text else {}), **({"smara_looks": True} if looks else {})}
        return json.dumps(message, ensure_ascii=False) + "\n"
    except Exception:  # noqa: BLE001 - a wording problem must never lose an approval request
        return line
