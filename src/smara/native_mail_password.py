"""Gmail with an app password, over IMAP and SMTP: the way to connect that needs no Google Cloud project.

The owner makes the 16-letter app password in their own Google account and types it into Settings. It is checked against
Google's two mail servers, kept in the encrypted vault and never handed to a model. The server names are fixed here, so a
saved password cannot be pointed anywhere else.

An app password opens far more than the two Gmail permissions of the Google sign-in, so this module does only three things
with it: sends one message, finds one message in Sent, and (crm_inbox) reads new inbox mail without changing it.
"""
from __future__ import annotations

from contextlib import contextmanager, suppress
from email import policy
from email.parser import BytesHeaderParser
import imaplib
import json
import re
import smtplib
import ssl
import time
import uuid

from .native_profiles import resolve_credential, read_object, write_object

ALIAS = "SMARA_GMAIL_APP_PASSWORD"
IMAP_HOST, SMTP_HOST = "imap.gmail.com", "smtp.gmail.com"
TIMEOUT = 20

NOT_ACCEPTED = ("Gmail did not accept this app password. Check the email address, or make a new app password. "
                "Changing your Google password switches old ones off.")
UNREACHABLE = "Gmail could not be reached. Check the internet connection and try again."


class NotSent(ValueError):
    """The message never left: nothing was handed to Gmail, so trying again cannot send it twice."""


def clean_password(value) -> str:
    """The 16 letters Google shows (with or without its spaces). Anything else is refused before it is sent anywhere,
    so a normal Google password typed here by mistake goes nowhere."""
    text = re.sub(r"\s+", "", value) if isinstance(value, str) else ""
    if not re.fullmatch(r"[A-Za-z]{16}", text):
        raise ValueError("That is not an app password. An app password is 16 letters that Google makes for you. "
                         "Do not type your normal Google password here.")
    return text.lower()


def saved() -> dict | None:
    """The connected app password, as {"email", "password", "method"}; None when this way is not set up."""
    raw = resolve_credential(ALIAS, allow_environment=False)
    if not raw:
        return None
    value = json.loads(raw)
    if not isinstance(value, dict) or not value.get("email") or not value.get("password"):
        raise ValueError("The saved app password is incomplete; connect again in Settings → Email")
    return {"email": str(value["email"]), "password": str(value["password"]), "method": "app_password"}


def _tls() -> ssl.SSLContext:
    return ssl.create_default_context()


@contextmanager
def inbox_session(credentials: dict):
    """A signed-in IMAP connection. Every failure comes out as a ValueError in plain words."""
    try:
        connection = imaplib.IMAP4_SSL(IMAP_HOST, 993, ssl_context=_tls(), timeout=TIMEOUT)
    except (OSError, imaplib.IMAP4.error):
        raise ValueError(UNREACHABLE) from None
    try:
        try:
            connection.login(credentials["email"], credentials["password"])
        except imaplib.IMAP4.error:
            raise ValueError(NOT_ACCEPTED) from None
        except OSError:
            raise ValueError(UNREACHABLE) from None
        try:
            yield connection
        except (OSError, imaplib.IMAP4.error):
            raise ValueError("Gmail could not be read") from None
    finally:
        with suppress(Exception):
            connection.logout()


@contextmanager
def _outbox(credentials: dict):
    """A signed-in SMTP connection. A failure here means nothing was sent."""
    try:
        connection = smtplib.SMTP_SSL(SMTP_HOST, 465, context=_tls(), timeout=TIMEOUT)
    except (OSError, smtplib.SMTPException):
        raise NotSent("Nothing was sent. " + UNREACHABLE) from None
    try:
        try:
            connection.login(credentials["email"], credentials["password"])
        except smtplib.SMTPAuthenticationError:
            raise NotSent("Nothing was sent. " + NOT_ACCEPTED) from None
        except (OSError, smtplib.SMTPException):
            raise NotSent("Nothing was sent. " + UNREACHABLE) from None
        yield connection
    finally:
        with suppress(Exception):
            connection.quit()


def send(credentials: dict, message) -> bool:
    """One message, once. True: Gmail took it. False: Gmail refused it. NotSent: it never left this PC.
    RuntimeError: the line broke while sending, so it may or may not have gone."""
    with _outbox(credentials) as connection:
        try:
            connection.send_message(message)
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError,
                smtplib.SMTPNotSupportedError):
            return False
        except (OSError, smtplib.SMTPException):
            raise RuntimeError("uncertain") from None
    return True


def _sent_folder(connection) -> str:
    """Gmail's Sent folder, whatever language it is named in: the one flagged \\Sent."""
    status, lines = connection.list()
    for line in lines if status == "OK" else []:
        match = re.match(rb'\((?P<flags>[^)]*)\) "[^"]*" (?P<name>.+)$', line or b"")
        if match and rb"\sent" in match["flags"].lower().split():
            return match["name"].decode("ascii")           # as the server wrote it, quotes and all
    raise ValueError("Gmail's Sent folder is hidden from mail apps (Gmail settings → Labels → Sent → Show in IMAP)")


def find_sent(credentials: dict, message_id_header: str) -> dict | None:
    """The one message in Sent with this Message-ID: {"id", "headers"}; None when there is not exactly one."""
    if not re.fullmatch(r"<[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+>", message_id_header):
        raise ValueError("Invalid message reference")
    with inbox_session(credentials) as connection:
        if connection.select(_sent_folder(connection), readonly=True)[0] != "OK":
            raise ValueError("Gmail could not be read")
        status, found = connection.uid("SEARCH", "HEADER", "Message-ID", f'"{message_id_header}"')
        numbers = found[0].split() if status == "OK" and found and found[0] else []
        if len(numbers) != 1:
            return None
        status, data = connection.uid("FETCH", numbers[0].decode(), "(X-GM-MSGID BODY.PEEK[HEADER])")
        part = next((item for item in data if isinstance(item, tuple)), None)
        if status != "OK" or part is None:
            raise ValueError("Gmail could not be read")
        headers = BytesHeaderParser(policy=policy.default).parsebytes(part[1])
        # Gmail's own message number; written in hex it is the id the Gmail API gives the same message.
        number = re.search(rb"X-GM-MSGID (\d+)", b" ".join(i[0] if isinstance(i, tuple) else i for i in data))
        return {"id": format(int(number[1]), "x") if number else "",
                "headers": {name.lower(): str(value) for name, value in headers.items()}}


def forget() -> None:
    """Removes the saved app password from this PC. The caller holds the management lock."""
    from .native_management import vault_path
    records = read_object(vault_path())
    if records.pop(ALIAS, None) is not None:
        write_object(vault_path(), records)


def connect(address: str, password: str) -> dict:
    """Signs in to both mail servers without sending anything, and only then saves. Replaces a Google sign-in, so there is
    never a question which of the two Smara is using."""
    from .native_management import management_lock, put_credential, vault_path
    from .native_outreach import TOKEN_ALIAS, address as checked
    from .native_mail_oauth import health_path
    credentials = {"email": checked(str(address or "").strip()), "password": clean_password(password)}
    with inbox_session(credentials):
        pass
    try:
        with _outbox(credentials):
            pass
    except NotSent as error:
        raise ValueError(str(error).removeprefix("Nothing was sent. ")) from None
    with management_lock():
        put_credential(ALIAS, json.dumps(credentials), "gmail")
        records = read_object(vault_path())
        if records.pop(TOKEN_ALIAS, None) is not None:
            write_object(vault_path(), records)
        # A Google sign-in still waiting in the browser must not take over afterwards.
        write_object(health_path(), {"state": "disconnected", "generation": uuid.uuid4().hex, "updated": time.time()})
    return {"connected": True, "detail": f"Connected {credentials['email']}. No email was sent."}
