"""The list of agent tools that run without asking the owner, pinned so that adding one is a deliberate, reviewed change.

Every tool the Desktop offers either raises an approval card or is on the list below. A new tool that is "approve"
(or a read-only readers tool) fails this test until someone reads what it can do and adds it here. The browser server
is not pinned here: its approval split is being reworked on its own (see native_browser.py).
"""
import os
import tomllib

import pytest

from smara.native_provider import ChatEndpoint, ResponsesAdapter
from smara.native_runtime import launch_options

# Runs without a card. Why each is acceptable:
#   readers   look-only: clock, public web pages and search, the project's own notes, local PDF layout check
#             (KNOWN GAP: fetch_url / web_search can carry text from the PC in the address; see test_native_security_engine.py)
#   docs      make new files inside the project (never over a file the owner changed), read the project's own documents,
#             work out figures from the project's own CSV/Excel files (table_calc; it only reads them, and saves results as new files),
#             new PDFs from the project's PDFs and pictures (doc_pdf_pages; originals untouched), and the owner's document format
#             (doc_format: only Smara's own format file, never a project file; at worst a document looks different);
#             an earlier copy of a file saved beside it under a new name (file_versions: nothing is overwritten)
#   video     make voice-less stills and MP4 files inside the project (the Sarvam voice tool asks)
#   team      read the team, hand a READ-ONLY background job to an employee; every change to the team or a skill asks
#   computer  each call still needs the owner's live, time-limited grant; send/submit/pay/delete steps use the confirmed twin
#   crm       the client desk's own local book: read it; add clients and leads (an address read from a message is saved as not
#             confirmed), notes (orders in them are flagged), deals, follow-ups, NEW fee bills, filed/received marks; draft a
#             routine (it runs only after its card); pause or stop one; the daily check (sends only what an approved routine covers).
#             Never without a card: any message to a client, imports, address changes, payments, due-date changes, settings,
#             switching a routine on. Only switched on in the client desk employee's own chats and jobs.
#   export    the export desk's own local book: read it; number a new export invoice (its PDF is a new file in the project); record a
#             payment from the bank's own document in the project (FIRA, credit advice); the review, tax estimate, GSTR-1 upload file
#             and EDF draft (new files; nothing is filed or sent); note that the owner filed an EDF. Never without a card: the owner's
#             details (the bank account clients pay into), a payment no bank document shows, which invoice a payment settles, and
#             cancelling an invoice. Only switched on in the export desk and client desk employees' own chats and jobs.
AUTO_APPROVED = {
    "smara_readers": {"current_time", "web_search", "academic_search", "source_page", "memory_read", "pdf_inspect"},
    "smara_docs": {"doc_make_docx", "doc_make_pdf", "doc_make_xlsx", "doc_make_pptx", "doc_make_poster", "doc_read", "table_calc",
                   "writing_style",        # reads the client's own texts; its save_as only makes a new file, like table_calc's
                   "doc_pdf_pages", "doc_format", "file_versions",
                   "sheet_edit"},          # writes a new version beside the owner's file; only what Smara made is changed in place
    "smara_video": {"video_new", "video_voices", "video_stills", "video_render"},
    "smara_team": {"team_list", "team_delegate", "team_result", "team_routines", "team_routine_pause", "skill_list", "skill_read", "team_tasks",
                   "skill_routine", "team_triggers", "team_trigger_pause"},   # pause, stop or resume only what the owner already approved          # a routine's card, or narrower, paused or stopped: never wider (docs/MANDATES.md)
    "smara_computer": {"computer_windows", "computer_launch", "computer_observe", "computer_act", "computer_steps", "excel_live", "tally_read",
                       "computer_look"},   # one screenshot to Gemma 4 (Smara's picture model), only for an app the owner ticked (their choice, 31 Dec 2026)
    "smara_crm": {"crm_find", "crm_client", "crm_add", "crm_note", "crm_deal", "crm_follow_up", "crm_invoice", "crm_filings", "crm_filed",
                  "crm_sweep", "crm_outbox", "crm_pipeline", "crm_plan", "crm_quote", "crm_duplicates", "crm_inbox",
                  "routine_learn", "routine_list", "routine_pause"},
    "smara_export": {"export_invoice", "export_payment", "export_review", "export_tax", "export_gstr1", "export_edf", "export_edf_filed",
                     "export_list"},
    # The business book: reading, drafts, files, and recording what happened (goods in, a supplier's bill, a production run).
    # Issuing, payments, stock and GST-rate changes, cancelling and the business's details ask every time.
    "smara_books": {"books_save", "books_import", "books_order", "books_deliver", "books_receive", "books_bill", "books_produce",
                    "books_find", "books_review", "books_reorder", "books_dues", "books_report", "books_routine_learn"},
}
ASKS = {
    "smara_docs": {"file_replace"},
    "smara_readers": {"document_ocr", "image_analyze", "fetch_url"},
    "smara_team": {"team_hire", "team_update", "team_remove", "team_remember", "team_routine", "team_trigger", "skill_save", "skill_forget", "skill_share",
                   "skill_routine_approve"},
    "smara_computer": {"computer_open_url", "computer_request_access", "computer_act_confirmed", "excel_save"},
    "smara_video": {"video_voice"},
    "smara_crm": {"crm_send", "crm_import", "crm_contact", "crm_payment", "crm_due_date", "crm_settings", "crm_merge", "routine_approve"},
    "smara_export": {"export_setup", "export_cancel", "export_payment_no_document", "export_match"},
    "smara_books": {"books_setup", "books_rate", "books_confirm", "books_payment", "books_adjust", "books_cancel", "books_routine_approve"},
}


@pytest.fixture()
def flags(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state" / "desktop.json"))
    monkeypatch.delenv("SMARA_DESKTOP_CREDENTIALS", raising=False)
    adapter = ResponsesAdapter(ChatEndpoint("http://127.0.0.1", "custom", ""))
    try:
        argv, _ = launch_options(adapter, home=tmp_path / "home", workspace=tmp_path, tools_enabled=True, interactive=True)
    finally:
        adapter.server.server_close()
        adapter.client.close()
    return argv


def settings(argv):
    out = {}
    for flag, value in zip(argv[::2], argv[1::2]):
        if flag == "-c" and "=" in value and not value.startswith("permissions.") and not value.startswith("projects="):
            key, raw = value.split("=", 1)
            out[key] = tomllib.loads("v = " + raw)["v"]
    return out


def approval_map(argv):
    values = settings(argv)
    servers = {key.split(".")[1] for key in values if key.startswith("mcp_servers.")} - {"smara_browser"}
    result = {}
    for server in servers:
        default = values.get(f"mcp_servers.{server}.default_tools_approval_mode")
        per_tool = {key.split(".")[3]: mode for key, mode in values.items()
                    if key.startswith(f"mcp_servers.{server}.tools.") and key.endswith(".approval_mode")}
        result[server] = (default, per_tool)
    return result


def test_only_the_reviewed_tools_run_without_a_card(flags):
    from smara import native_books, native_computer, native_crm, native_docs, native_export, native_team, native_tools, native_video
    tools = {"smara_crm": {t["name"]: t for t in native_crm.TOOLS},"smara_readers": {t["name"]: t for t in native_tools.TOOLS},
             "smara_docs": {t["name"]: t for t in native_docs.TOOLS},
             "smara_video": {t["name"]: t for t in native_video.TOOLS},
             "smara_team": {t["name"]: t for t in native_team.TOOLS},
             "smara_computer": {t["name"]: t for t in native_computer.TOOLS},
             "smara_export": {t["name"]: t for t in native_export.TOOLS},
             "smara_books": {t["name"]: t for t in native_books.TOOLS}}
    found = approval_map(flags)
    assert set(found) == set(AUTO_APPROVED)
    for server, (default, per_tool) in found.items():
        auto, asks = set(), set()
        for name, spec in tools[server].items():
            mode = per_tool.get(name, default)
            if mode == "prompt":
                asks.add(name)
            elif mode == "approve" or (mode is None and spec["annotations"]["readOnlyHint"]):   # no setting: the engine skips the card for read-only tools
                auto.add(name)
            else:
                asks.add(name)              # no setting and not read-only: the engine asks
        assert auto == AUTO_APPROVED[server], f"{server}: tools that run without a card changed: {sorted(auto ^ AUTO_APPROVED[server])}"
        assert asks >= ASKS.get(server, set()), f"{server}: these must still ask: {sorted(ASKS.get(server, set()) - asks)}"


def test_the_project_folder_is_marked_untrusted_so_its_own_settings_are_not_loaded(flags, tmp_path):
    rule = next(value for flag, value in zip(flags[::2], flags[1::2]) if flag == "-c" and value.startswith("projects="))
    table = tomllib.loads(rule)["projects"]
    assert table == {str(tmp_path.resolve()): {"trust_level": "untrusted"}}


def test_the_trust_rule_survives_backslashes_quotes_and_non_latin_folder_names(tmp_path):
    from smara.native_secret_paths import untrusted_project_flags
    folder = tmp_path / 'दुकान "main" shop'          # not created: only the spelling of the path matters (Windows folders cannot hold a quote)
    rule = untrusted_project_flags(folder)
    assert rule[0] == "-c"
    assert tomllib.loads(rule[1])["projects"] == {os.path.abspath(folder): {"trust_level": "untrusted"}}


# The owner's Odoo (native_odoo), present only once one is connected in Settings > Connectors. Without a card: reading, and work
# done by code on what was read (GST summary, dues, reorder list and payment-reminder DRAFTS saved as files in the project; nothing
# is sent), and drafting a routine (it runs only after its card). Drafts in Odoo raise a card that only the owner's Auto mode answers
# by itself (native_ask_policy.ODOO_DRAFTS); confirming, posting, payments, cancelling and approving a routine always ask.
ODOO_AUTO = {"odoo_status", "odoo_find", "odoo_get", "odoo_report", "odoo_dues_drafts", "odoo_routine_learn"}
ODOO_ASKS = {"odoo_save_contact", "odoo_save_lead", "odoo_draft_quote", "odoo_draft_invoice", "odoo_draft_bill", "odoo_draft_purchase", "odoo_note",
             "odoo_confirm", "odoo_post", "odoo_register_payment", "odoo_cancel", "odoo_routine_approve"}


def test_odoo_tools_exist_only_when_connected_and_only_reading_runs_without_a_card(tmp_path, monkeypatch, flags):
    from smara import native_odoo
    from smara.native_profiles import protect, write_object
    assert "smara_odoo" not in approval_map(flags)
    write_object(native_odoo.folder() / "odoo.json", {"url": "https://odoo.example.com", "database": "made_up", "key": protect("made-up-key-000000000000"),
                                                      "company": "Made-up Traders"})
    adapter = ResponsesAdapter(ChatEndpoint("http://127.0.0.1", "custom", ""))
    try:
        argv, environment = launch_options(adapter, home=tmp_path / "home2", workspace=tmp_path, tools_enabled=True, interactive=True)
    finally:
        adapter.server.server_close()
        adapter.client.close()
    default, per_tool = approval_map(argv)["smara_odoo"]
    assert default == "prompt" and set(per_tool) == {t["name"] for t in native_odoo.TOOLS}
    assert {name for name, mode in per_tool.items() if mode == "approve"} == ODOO_AUTO
    assert {name for name, mode in per_tool.items() if mode == "prompt"} == ODOO_ASKS
    assert "made-up-key" not in " ".join(argv) + " ".join(environment.values())
