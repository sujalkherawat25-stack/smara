"""Four things seen live on 4 Dec 2026, fixed as general rules rather than one-off patches:

1. Rules the owner typed on an earlier day (TDS rates) got 'Not checked against the Act text' when applied the next day: the
   owner's own words count as a source wherever they were said, while Smara's own earlier replies never do.
2. A report sent at 12:20 went out again at 12:22: gst_reconcile(send=false) made fresh copies and send_file_to_owner sent them.
   Every file now passes one check: the same file, the same content, or the same part of a report already sent.
3. Asked which 14 invoices were missing from 2B, the reply named 2 ('the tool showed me the first two'): a cut list now says how
   many rows there are and how to read every one of them.
4. Asked for its team's website, Smara said it could not tell which 'Smara' was its own; asked for its specs, it read out the
   server's hardware; asked to file a GST return, it offered to walk the portal while the person typed their login and OTP.
"""
import asyncio
import io
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from openpyxl import Workbook

from src import identity
from src.agent import ca_reports, extras, law_checks, sheet_tools
from src.agent.policy import SessionCtx
from src.agent.prompt import build_system
from src.ingest import owner_flow, site_pages
from test_agent_db import env  # noqa: F401

SYSTEM = (
    "You are Smara ...\n"
    "Rules the owner set for your work (follow them):\n"
    "- Shop: TDS checking rules: 194C individual/HUF 1%, company 2%; 194J 10%; 194I 10%; 194H 2%. (told 03 Dec; owner's words: "
    "\"Use these rules: 194C individual/HUF 1%. Company 2%, no TDS on single payment of rupees 30,000 or less. 194 J 10%, 194 I 10%, "
    "194H 2%, no PAN 20%.\")\n"
    "Earlier chats with the owner on Telegram and WhatsApp, oldest first:\n"
    "[03 Dec 18:33 WhatsApp] You: Before I check it, tell me the rates: 194H 2%? (it went up to 5% from 1 Oct 2024)\n"
    "[03 Dec 18:34 WhatsApp] Owner: Check TDS on these payments. 194C individual/HUF 1%, company 2%. 194J 10%, 194I 10%, 194H 2%.\n")


def chat():
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "[The owner attached a file: file_ref=local:x:tds.xlsx]"}]


# ---------------------------------------------------------------------------------------- 1. the owner's own rules
def test_rules_the_owner_gave_on_an_earlier_day_are_their_words_not_a_citation_from_memory():
    reply = ("I'll check it with the rates you gave me yourself (on 3 Dec): 194C individual/HUF 1%, company 2%; 194J 10%; 194I 10%; "
             "194H 2%.")
    assert law_checks.ungrounded(chat(), reply) == []
    assert [c["shown"] for c in law_checks.ungrounded(chat()[1:], reply)] == ["194C", "194J", "194I", "194H"]   # without them: flagged


def test_smaras_own_earlier_reply_never_vouches_for_itself_and_a_new_rate_is_still_caught():
    assert law_checks.ungrounded(chat(), "194H went up to 5% from 1 Oct 2024.")            # only Smara ever said it
    assert [c["shown"] for c in law_checks.ungrounded(chat(), "Under 194C a company pays 5%.")] == ["194C: 5%"]


# ---------------------------------------------------------------------------------------- 2. one check for every file sent
def xlsx(rows, made: datetime) -> bytes:
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    wb.properties.created = wb.properties.modified = made
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_the_same_content_made_twice_has_one_key_and_other_content_another():
    a = xlsx([["Supplier", "ITC"], ["Sample Traders", 4914]], datetime(2026, 12, 4, 12, 20))
    b = xlsx([["Supplier", "ITC"], ["Sample Traders", 4914]], datetime(2026, 12, 4, 12, 22))
    c = xlsx([["Supplier", "ITC"], ["Sample Traders", 4915]], datetime(2026, 12, 4, 12, 22))
    assert a != b and ca_reports.content_key(a, "r.xlsx") == ca_reports.content_key(b, "GSTR2B.xlsx")
    assert ca_reports.content_key(a, "r.xlsx") != ca_reports.content_key(c, "r.xlsx")
    pdf = b"%PDF-1.7\n1 0 obj << /Title (GSTR-2B) /CreationDate (D:20261204122000+05'30') >>\ntrailer << /ID [<ab><cd>] >>"
    again = pdf.replace(b"122000", b"122200").replace(b"<ab><cd>", b"<ef><01>")
    assert ca_reports.content_key(pdf, "r.pdf") == ca_reports.content_key(again, "r.pdf")
    assert ca_reports.content_key(pdf, "r.pdf") != ca_reports.content_key(pdf.replace(b"GSTR-2B", b"GSTR-2A"), "r.pdf")
    assert ca_reports.content_key(b"not a zip", "x.xlsx").startswith("content:")


@pytest.fixture
def outbox(monkeypatch):
    """The owner's sent lines as the database keeps them, and the send itself, without a database or a phone."""
    sent: list[dict] = []
    files = {}

    async def sent_before(app, ctx, *keys):
        return [r for r in sent if any(k and f" {k} " in f" {r['ref']} " for k in keys)]

    async def send_doc(app, tenant, data, name, mime, caption, ref=None, **kw):
        sent.append({"created_at": datetime.now(timezone.utc), "content": f"[sent file: {name}] {caption}", "ref": ref})
        return "whatsapp"

    async def nothing(*a, **k):
        return None

    async def tenant(pool, tid):
        return SimpleNamespace(id=tid)
    monkeypatch.setattr(ca_reports, "sent_before", sent_before)
    monkeypatch.setattr(extras, "send_document_to_owner", send_doc)
    monkeypatch.setattr(sheet_tools, "edit_problems", nothing)
    monkeypatch.setattr(sheet_tools, "rows_removed", nothing)
    monkeypatch.setattr("src.tenants.by_id", tenant)
    app = SimpleNamespace(state=SimpleNamespace(pool=object(), sandbox=SimpleNamespace(read_output=lambda job, name: files[(job, name)])))
    return SimpleNamespace(app=app, sent=sent, files=files, ctx=SessionCtx("s", "t", "TRUSTED"))


def send(o, ref, **args):
    return asyncio.run(extras.send_file_to_owner(o.app, o.ctx, {"file_ref": ref, **args}))


def test_a_report_remade_with_send_false_is_not_sent_again_but_both_its_files_go_out_once(outbox):
    o = outbox
    made = datetime(2026, 12, 4, 12, 20)
    pdf1 = b"%PDF-1.7 GSTR-2B report /CreationDate (D:20261204122053)"
    o.files.update({("j1", "r.pdf"): pdf1, ("j2", "GSTR2B.xlsx"): xlsx([["a", 1]], made)})
    for ref in ("sandbox:j1:r.pdf", "sandbox:j2:GSTR2B.xlsx"):          # deliver(send=True) passes its report fingerprint
        assert asyncio.run(extras.send_file_to_owner(o.app, o.ctx, {"file_ref": ref}, report_ref="report:abc"))["sent"]
    assert len(o.sent) == 2                                              # the Excel was not stopped by the PDF of the same report
    # two minutes later the same report is remade without sending (fresh names in the sandbox), then sent by hand
    o.files.update({("j3", "r.pdf"): pdf1.replace(b"122053", b"122253") + b" again", ("j4", "GSTR2B.xlsx"): xlsx([["a", 1]], made)})
    ca_reports.remember_made("sandbox:j3:r.pdf", "report:abc")
    ca_reports.remember_made("sandbox:j4:GSTR2B.xlsx", "report:abc")
    for ref in ("sandbox:j3:r.pdf", "sandbox:j4:GSTR2B.xlsx"):
        r = send(o, ref)
        assert r["sent"] is False and "already sent" in r["already_sent"] and "resend=true" in r["already_sent"]
    assert len(o.sent) == 2
    assert send(o, "sandbox:j4:GSTR2B.xlsx", resend=True)["sent"] and len(o.sent) == 3      # the owner asked for it again


def test_a_file_made_again_by_any_tool_with_the_same_content_is_not_sent_twice(outbox):
    o = outbox
    o.files.update({("j1", "plan.xlsx"): xlsx([["Week", "Topic"], [1, "Algebra"]], datetime(2026, 12, 4, 9)),
                    ("j2", "plan.xlsx"): xlsx([["Week", "Topic"], [1, "Algebra"]], datetime(2026, 12, 4, 9, 5)),
                    ("j3", "plan.xlsx"): xlsx([["Week", "Topic"], [1, "Geometry"]], datetime(2026, 12, 4, 9, 6))})
    assert send(o, "sandbox:j1:plan.xlsx")["sent"]
    assert send(o, "sandbox:j2:plan.xlsx")["sent"] is False
    assert send(o, "sandbox:j3:plan.xlsx")["sent"]                     # changed content goes out
    assert all("content:" in r["ref"] for r in o.sent)


# ---------------------------------------------------------------------------------------- 3. a cut list says how to get all of it
def test_a_cut_list_says_how_many_rows_there_are_and_how_to_read_every_one():
    missing = [{"supplier": f"S{i}", "invoice": f"INV/{i}", "itc_rupees": 1000 + i} for i in range(14)]
    res = {"summary_lines": ["In your books but NOT in GSTR-2B: 14 invoices"], "next": "n", "in_books_not_in_2b": missing,
           "files_made": ["r.pdf", "GSTR2B_reconciliation.xlsx"],
           "excel_with_every_row": {"file_ref": "sandbox:j9:GSTR2B_reconciliation.xlsx", "sheets": ["Summary", "In books, not in 2B"]}}
    out = ca_reports.compact(res, ("summary_lines", "next"))
    assert out["in_books_not_in_2b_shown"] == "first 5 of 14" and len(out["in_books_not_in_2b"]) == 5
    assert list(out)[2] == "every_row" and "query_spreadsheet(file_ref='sandbox:j9:GSTR2B_reconciliation.xlsx'" in out["every_row"]
    assert "In books, not in 2B" in out["every_row"] and "never pass those rows off as all" in out["every_row"]
    assert out["files_made"] == ["r.pdf", "GSTR2B_reconciliation.xlsx"] and "excel_with_every_row" not in out
    whole = ca_reports.compact({**res, "in_books_not_in_2b": missing[:4]}, ("summary_lines", "next"))
    assert "every_row" not in whole and not any(k.endswith("_shown") for k in whole)          # nothing cut, nothing to say


# ---------------------------------------------------------------------------------------- 4. what Smara knows about itself
def test_smara_knows_who_makes_it_where_its_pages_are_and_what_it_cannot_do():
    block = " ".join((identity.CORE + identity.prompt_block()).split())        # what a turn asking about Smara reads
    for fact in ("Syntarus", "ai.syntarus.com", "ai.syntarus.com/privacy", "hello@syntarus.com", "Never search the web about yourself",
                 "DELETE MY ACCOUNT", "DELETE ALL FILES", "'delete 3'", "file a return", "passwords or OTPs",
                 "or to walk them through a portal", "Keep internal details private", "hardware", "cloud provider",
                 "www.syntarus.com", "Continuum", identity.STORE_URL, "out now for everyone", "login ABCD-EFGH"):
        assert fact in block, fact
    assert site_pages.EMAIL == identity.EMAIL                       # the site and the agent give one address
    assert identity.COMMANDS in owner_flow.HELP and "DELETE MY ACCOUNT" in owner_flow.HELP and len(owner_flow.HELP) < 1600
    assert "glm" not in block.lower() and "oracle" not in block.lower()
    assert json.dumps(identity.self_knowledge())                    # plain text, no format placeholders left
    assert "{" not in identity.self_knowledge()


async def test_with_no_pc_connected_smara_is_told_that_sign_in_work_cannot_be_done_from_the_chat(env):
    system = await build_system(env.app, env.t, "TRUSTED", query="can you file my gst return")
    assert "has NOT connected a PC" in system and "Smara for Windows" in system
    async with env.pool.connection() as c:
        await c.execute("INSERT INTO bridge_devices (tenant_id, name, token_hash, last_seen_at) VALUES (%s, 'Laptop', 'h1', now())", (env.t.id,))
    assert "has NOT connected a PC" not in await build_system(env.app, env.t, "TRUSTED", query="can you file my gst return")


def test_a_file_kept_for_a_closed_window_counts_as_on_its_way_and_is_asked_to_be_held(outbox, monkeypatch):
    o = outbox
    holds = []

    async def held(app, tenant, data, name, mime, caption, ref=None, hold=False, **kw):
        holds.append(hold)
        return "held"
    monkeypatch.setattr(extras, "send_document_to_owner", held)
    o.files[("j9", "news.pdf")] = b"%PDF-1.7 made-up news"
    r = send(o, "sandbox:j9:news.pdf")
    assert holds == [True] and r["queued_until_owner_reachable"] is True and r["sent"] is False
    assert "do not send it again" in r["note"]
