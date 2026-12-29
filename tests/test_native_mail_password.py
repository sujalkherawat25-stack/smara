"""Gmail with an app password, against a stand-in Gmail on this machine.

The real imaplib and smtplib talk to two small local servers, so the commands Smara sends and the replies it reads are
the library's own. No mailbox, account or real send is used.
"""
import base64
import datetime as dt
from email.message import EmailMessage
import imaplib
import smtplib
import socketserver
import threading
import time

import pytest

from smara import crm_desk, crm_inbox, native_management as management, native_mail_password as by_password
from smara import native_outreach as mail, native_profiles
from smara.crm_store import CrmStore

OWNER, GOOD = "owner@example.org", "abcdefghijklmnop"


class Gmail:
    """What both stand-in servers share: the password that works, the mailbox, and a record of what was asked."""

    def __init__(self):
        self.password, self.inbox, self.sent, self.commands, self.outgoing = GOOD, [], [], [], []
        self.refuse_recipient = self.drop_after_data = False
        self.connections = 0

    def add(self, sender, subject, body, *, arrived=None, raw=None, headers=None):
        if raw is None:
            message = EmailMessage()
            message["From"], message["To"], message["Subject"] = sender, OWNER, subject
            for name, value in (headers or {}).items():
                message[name] = value
            message.set_content(body)
            raw = message.as_bytes()
        number = len(self.inbox) + 1
        self.inbox.append({"uid": number, "msgid": 1800000000000000000 + number, "arrived": arrived or time.time() + 5,
                           "raw": raw})
        return format(1800000000000000000 + number, "x")


def _stamp(moment):
    when = dt.datetime.fromtimestamp(moment, dt.timezone.utc)
    return f"{when.day:2d}-{crm_inbox.MONTHS[when.month - 1]}-{when.year} {when:%H:%M:%S} +0000"


class ImapHandler(socketserver.StreamRequestHandler):
    def say(self, line):
        self.wfile.write(line.encode() + b"\r\n")

    def literal(self, start, data):
        self.wfile.write(f"* {start} {{{len(data)}}}\r\n".encode() + data + b")\r\n")

    def handle(self):
        gmail, box = self.server.gmail, []
        gmail.connections += 1
        self.say("* OK stand-in Gmail")
        while line := self.rfile.readline().decode().rstrip("\r\n"):
            tag, command, *rest = line.split(" ", 2)
            rest = rest[0] if rest else ""
            command = command.upper()
            if command != "LOGIN":                               # the record never holds the password
                gmail.commands.append(f"{command} {rest}".strip())
            if command == "CAPABILITY":
                self.say("* CAPABILITY IMAP4rev1 X-GM-EXT-1")
            elif command == "LOGIN":
                if rest != f'{OWNER} "{gmail.password}"':
                    self.say(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials")
                    continue
            elif command == "LIST":
                self.say('* LIST (\\HasNoChildren) "/" "INBOX"')
                self.say('* LIST (\\HasNoChildren \\Sent) "/" "[Gmail]/Gesendet"')
            elif command in ("EXAMINE", "SELECT"):
                box = gmail.sent if "Gesendet" in rest else gmail.inbox
                self.say(f"* {len(box)} EXISTS")
            elif command == "UID":
                self.uid(rest, box)
            elif command == "LOGOUT":
                self.say("* BYE")
                self.say(f"{tag} OK done")
                return
            self.say(f"{tag} OK done")

    def uid(self, rest, box):
        verb, rest = rest.split(" ", 1)
        if verb == "SEARCH":
            found = [m for m in box if not rest.startswith("HEADER") or rest.split(" ", 2)[2].strip('"').encode() in m["raw"]]
            self.say("* SEARCH " + " ".join(str(m["uid"]) for m in found))
            return
        numbers, items = rest.split(" ", 1)
        wanted = {int(n) for n in numbers.split(",")}
        for message in (m for m in box if m["uid"] in wanted):
            uid, msgid = message["uid"], message["msgid"]
            if "INTERNALDATE" in items:
                self.say(f'* {uid} FETCH (X-GM-MSGID {msgid} UID {uid} INTERNALDATE "{_stamp(message["arrived"])}")')
            elif "BODY.PEEK[HEADER]" in items:
                head = message["raw"].split(b"\n\n", 1)[0] + b"\n\n"
                self.literal(f"{uid} FETCH (X-GM-MSGID {msgid} UID {uid} BODY[HEADER]", head)
            else:
                assert items.startswith("(BODY.PEEK[]<0."), items
                self.literal(f"{uid} FETCH (UID {uid} BODY[]<0>", message["raw"])


class SmtpHandler(socketserver.StreamRequestHandler):
    def say(self, line):
        self.wfile.write(line.encode() + b"\r\n")

    def handle(self):
        gmail = self.server.gmail
        gmail.connections += 1
        self.say("220 stand-in Gmail")
        while line := self.rfile.readline().decode().rstrip("\r\n"):
            command = line.split(" ", 1)[0].upper()
            if command in ("EHLO", "HELO"):
                self.say("250-stand-in")
                self.say("250 AUTH PLAIN")
            elif command == "AUTH":
                given = base64.b64decode(line.split(" ")[2]).split(b"\0")
                ok = given[1:] == [OWNER.encode(), gmail.password.encode()]
                self.say("235 accepted" if ok else "535 bad credentials")
            elif command == "RCPT":
                self.say("550 no such person" if gmail.refuse_recipient else "250 ok")
            elif command == "DATA":
                self.say("354 go on")
                data = b""
                while (part := self.rfile.readline()) not in (b".\r\n", b""):
                    data += part
                if gmail.drop_after_data:
                    return
                gmail.outgoing.append(data)
                number = len(gmail.sent) + 1
                gmail.sent.append({"uid": number, "msgid": 1900000000000000000 + number, "arrived": time.time(),
                                   "raw": data.replace(b"\r\n", b"\n")})
                self.say("250 queued")
            elif command == "QUIT":
                self.say("221 bye")
                return
            else:
                self.say("250 ok")


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, handler, gmail):
        super().__init__(("127.0.0.1", 0), handler)
        self.gmail = gmail
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()


@pytest.fixture
def gmail(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state" / "desktop.json"))
    monkeypatch.setenv("SMARA_DESKTOP_CREDENTIALS", str(tmp_path / "state" / "credentials.json"))
    monkeypatch.delenv("SMARA_CRM_FAKE_INBOX", raising=False)
    monkeypatch.delenv("SMARA_CRM_FAKE_SEND", raising=False)
    hide = lambda s: "hidden:" + base64.b64encode(s.encode()).decode()
    show = lambda s: base64.b64decode(s.removeprefix("hidden:")).decode()
    for module in (management, mail):
        monkeypatch.setattr(module, "protect", hide)
    for module in (native_profiles, mail):
        monkeypatch.setattr(module, "unprotect", show)
    state = Gmail()
    imap, smtp = Server(ImapHandler, state), Server(SmtpHandler, state)
    plain_imap, plain_smtp = imaplib.IMAP4, smtplib.SMTP
    hosts = []

    def to_imap(host, port, ssl_context=None, timeout=None):
        hosts.append((host, port, ssl_context.check_hostname))
        return plain_imap("127.0.0.1", imap.server_address[1], timeout=10)

    def to_smtp(host, port, context=None, timeout=None):
        hosts.append((host, port, context.check_hostname))
        return plain_smtp("127.0.0.1", smtp.server_address[1], timeout=10, local_hostname="test.invalid")

    monkeypatch.setattr(by_password.imaplib, "IMAP4_SSL", to_imap)
    monkeypatch.setattr(by_password.smtplib, "SMTP_SSL", to_smtp)
    state.hosts, state.root = hosts, tmp_path
    yield state
    for server in (imap, smtp):
        server.shutdown()
        server.server_close()


def vault(state):
    path = state.root / "state" / "credentials.json"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_only_an_app_password_is_ever_sent_anywhere(gmail):
    assert by_password.clean_password("ABCD efgh ijkl mnop") == GOOD
    for wrong in ("MyOwnPassw0rd!", "abcdefghijklmno", "abcdefghijklmnopq", "abcd-efgh-ijkl-mnop", "", None):
        with pytest.raises(ValueError, match="not an app password"):
            by_password.connect(OWNER, wrong)
    with pytest.raises(ValueError):
        by_password.connect("Owner <owner@example.org>", GOOD)
    assert gmail.connections == 0 and vault(gmail) == ""


def test_connect_checks_both_servers_sends_nothing_and_keeps_the_password_protected(gmail):
    result = by_password.connect("  Owner@Example.org ", "abcd efgh ijkl mnop")
    assert result["connected"] and GOOD not in str(result)
    assert gmail.hosts == [("imap.gmail.com", 993, True), ("smtp.gmail.com", 465, True)]
    assert gmail.outgoing == [] and GOOD not in vault(gmail)
    assert mail.account() == {"email": OWNER, "password": GOOD, "method": "app_password"}
    status = mail.status()
    assert status["connected"] and status["sender"] == OWNER and status["method"] == "app_password"
    assert GOOD not in str(status)


def test_a_wrong_password_saves_nothing_and_is_not_repeated_back(gmail):
    with pytest.raises(ValueError, match="did not accept") as refused:
        by_password.connect(OWNER, "zzzzzzzzzzzzzzzz")
    assert "zzzz" not in str(refused.value) and vault(gmail) == ""
    assert not mail.status()["connected"]


def test_settings_connect_and_disconnect(gmail):
    work = gmail.root / "work"
    work.mkdir()
    management.manage({"operation": "add_project", "workspace": str(work)})
    management.put_credential(mail.TOKEN_ALIAS, '{"old": "google sign-in"}', "gmail")
    request = {"action": "connect_password", "workspace": str(work), "email": OWNER, "password": GOOD}
    assert management.manage({"operation": "outreach", "outreach": request})["connected"]
    assert mail.TOKEN_ALIAS not in vault(gmail), "one way of connecting at a time"
    listed = management.manage({"operation": "outreach", "outreach": {"action": "list", "workspace": str(work)}})
    assert listed["status"]["sender"] == OWNER and GOOD not in str(listed)
    management.manage({"operation": "outreach", "outreach": {"action": "disconnect", "workspace": str(work)}})
    assert by_password.ALIAS not in vault(gmail) and not mail.status()["connected"]


def test_the_account_is_connected_before_any_project_is_added(gmail):
    def ask(action, **values):
        return management.manage({"operation": "outreach", "outreach": {"action": action, "workspace": "", **values}})

    first = ask("list")
    assert first["drafts"] == [] and not first["status"]["connected"]
    assert ask("connect_password", email=OWNER, password=GOOD)["connected"]
    assert ask("list")["status"]["sender"] == OWNER
    with pytest.raises(ValueError, match="project folder"):     # a draft still belongs to a project
        ask("send", id="0" * 32, content_hash="x")
    ask("disconnect")
    assert not mail.status()["connected"]


def test_new_mail_is_read_without_marking_it_and_only_once(gmail):
    by_password.connect(OWNER, GOOD)
    store = CrmStore(gmail.root / "crm.sqlite")
    crm_inbox.configure(store, on=True)
    gmail.add("Old Client <old@example.example>", "Enquiry", "price please", arrived=time.time() - 3600)
    lead = gmail.add("Meera Shah <meera@example.example>", "Website enquiry", "Hello, how much would a website cost? ₹ budget")
    gmail.add("Shop <offers@shop.example>", "Sale", "price list", headers={"List-Unsubscribe": "<mailto:x@shop.example>"})
    hindi = EmailMessage()
    hindi["From"], hindi["To"], hindi["Subject"] = "रवि कुमार <ravi@example.example>", OWNER, "Quotation चाहिए"
    hindi.add_alternative("<html><style>p{}</style><p>Please send a <b>quotation</b></p></html>", subtype="html")
    hindi.add_attachment(b"secret,sheet", maintype="text", subtype="plain", filename="list.txt")
    gmail.add("", "", "", raw=hindi.as_bytes())

    out = crm_inbox.check(store, force=True)
    assert not out["error"] and sorted(lead_["name"] for lead_ in out["new_leads"]) == ["Meera Shah", "रवि कुमार"]
    assert not store.find("Old Client"), "mail from before it was switched on is not read"
    with store.connect() as db:
        notes = " ".join(" ".join(row["text"].split()) for row in db.execute("SELECT text FROM notes"))
        seen = {row["message_id"] for row in db.execute("SELECT message_id FROM mail_seen")}
    assert "Please send a quotation" in notes and "₹ budget" in notes and "secret,sheet" not in notes
    assert "<b>" not in notes and "p{}" not in notes
    assert lead in seen, "the same id the Gmail API would give, so changing how Gmail is connected reads nothing twice"
    search = next(c for c in gmail.commands if c.startswith("UID SEARCH"))
    assert "SINCE " in search and 'X-GM-RAW "-category:promotions -category:social -from:me"' in search
    assert "EXAMINE INBOX" in gmail.commands
    assert not [c for c in gmail.commands if c.startswith(("SELECT", "UID STORE", "STORE", "EXPUNGE"))]

    asked = len(gmail.commands)
    again = crm_inbox.check(store, force=True)
    assert not again["new_leads"] and not [c for c in gmail.commands[asked:] if "BODY" in c]


def test_a_changed_password_is_reported_on_the_page_not_raised(gmail):
    by_password.connect(OWNER, GOOD)
    store = CrmStore(gmail.root / "crm.sqlite")
    crm_inbox.configure(store, on=True)
    gmail.password = "qqqqqqqqqqqqqqqq"
    out = crm_inbox.check(store, force=True)
    assert "did not accept" in out["error"] and GOOD not in out["error"]


def queued(**changes):
    return {"id": "m1", "recipient": "client@example.example", "subject": "Your quotation", "text": "नमस्ते — ₹500",
            "attachment": "", **changes}


def test_client_desk_sending_says_sent_refused_unsure_or_not_sent(gmail):
    by_password.connect(OWNER, GOOD)
    quote = gmail.root / "quote.pdf"
    quote.write_bytes(b"%PDF-1.4 synthetic")
    assert crm_desk._gmail_send(queued(attachment=str(quote))) is True
    sent = gmail.outgoing[0]
    assert b"To: client@example.example" in sent and b'filename="quote.pdf"' in sent
    assert f"From: {OWNER}".encode() in sent

    gmail.refuse_recipient = True
    assert crm_desk._gmail_send(queued()) is False
    gmail.refuse_recipient, gmail.drop_after_data = False, True
    with pytest.raises(RuntimeError):
        crm_desk._gmail_send(queued())
    gmail.drop_after_data, gmail.password = False, "qqqqqqqqqqqqqqqq"
    with pytest.raises(by_password.NotSent, match="Nothing was sent"):
        crm_desk._gmail_send(queued())
    assert len(gmail.outgoing) == 1


def test_a_reviewed_draft_is_sent_once_and_found_in_sent(gmail, monkeypatch):
    by_password.connect(OWNER, GOOD)
    monkeypatch.setattr(mail, "config", lambda: {"enabled": True, "client_id": "", "allowlist": ["hello@example.org"],
                                                 "daily_limit": 5})
    store = mail.OutreachStore(gmail.root / "outreach.sqlite")
    sources = {"s": {"final_url": "https://example.org/contact", "text": "Contact hello@example.org to discuss a pilot."}}
    row = store.create(gmail.root, {"company": "Example", "company_domain": "example.org", "to": "hello@example.org",
                                    "subject": "Synthetic pilot", "text": "Hello, a synthetic draft.",
                                    "evidence": [{"source_id": "s", "claim": "Published contact",
                                                  "quote": sources["s"]["text"]}]}, sources)

    gmail.password = "qqqqqqqqqqqqqqqq"
    with pytest.raises(ValueError, match="Nothing was sent"):
        store.send(row["id"], gmail.root, row["content_hash"])
    assert store.get(row["id"], gmail.root)["state"] == "draft" and gmail.outgoing == []

    gmail.password = GOOD
    assert store.send(row["id"], gmail.root, row["content_hash"])["state"] == "accepted"
    with pytest.raises(ValueError, match="already"):
        store.send(row["id"], gmail.root, row["content_hash"])
    checked = store.reconcile(row["id"], gmail.root)
    assert checked["state"] == "sent_verified" and checked["message_id"] == format(1900000000000000001, "x")
    assert len(gmail.outgoing) == 1


def test_a_draft_whose_line_broke_is_unknown_and_never_resent(gmail, monkeypatch):
    by_password.connect(OWNER, GOOD)
    monkeypatch.setattr(mail, "config", lambda: {"enabled": True, "client_id": "", "allowlist": ["hello@example.org"],
                                                 "daily_limit": 5})
    store = mail.OutreachStore(gmail.root / "outreach.sqlite")
    sources = {"s": {"final_url": "https://example.org/contact", "text": "Contact hello@example.org to discuss a pilot."}}
    row = store.create(gmail.root, {"company": "Example", "company_domain": "example.org", "to": "hello@example.org",
                                    "subject": "Synthetic pilot", "text": "Hello, a synthetic draft.",
                                    "evidence": [{"source_id": "s", "claim": "Published contact",
                                                  "quote": sources["s"]["text"]}]}, sources)
    gmail.drop_after_data = True
    assert store.send(row["id"], gmail.root, row["content_hash"])["state"] == "unknown"
    with pytest.raises(ValueError, match="already"):
        store.send(row["id"], gmail.root, row["content_hash"])
    assert store.reconcile(row["id"], gmail.root)["state"] == "unknown", "not in Sent is no proof either way"
