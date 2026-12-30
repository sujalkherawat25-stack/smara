"""Mandates against the real engine (docs/MANDATES.md): real jobs for the CA desk employee, with a scripted model, run a skill three
times with the owner tapping every card; the owner approves the routine card once; the next job asks nothing for steps inside the
card and still asks for everything else. Three made-up chains: a monthly document request to a client group, a GSTR-1 file saved
to a client's folder, and a month-end Excel report. Made-up data only; messages go to a file (SMARA_CRM_FAKE_SEND), never to anyone."""
from __future__ import annotations

import csv
import json
import time
from types import SimpleNamespace

import pytest

import scripted_engine as se
from smara import native_mandates as m, native_skills
from smara.crm_store import CrmStore
from smara.export_core import _GST_ALPHABET

pytestmark = pytest.mark.skipif(not se.runnable(), reason="needs Windows and the built smara-native.exe (set SMARA_NATIVE_BINARY)")

DOC_SKILL = {"name": "Monthly document request", "when_to_use": "Every month, ask the GST monthly clients for their documents",
             "steps": ["Find the clients filing GST monthly (crm_find gst monthly)", "Send each one the doc_request email (crm_send)",
                       "Report who was asked"], "checks": ["Every GST monthly client with missing documents was asked"]}
GST_SKILL = {"name": "GSTR-1 file", "when_to_use": "Make the GSTR-1 B2B file from the client's sales register",
             "steps": ["Read Clients/Indigo/Sales/<month>.csv with table_calc", "Write Clients/Indigo/GST/<month>/GSTR1_B2B.csv with GSTIN, Invoice, Taxable Value"],
             "checks": ["Every GSTIN in the file is valid", "The number of invoices equals the sales register",
                        "Total of Taxable Value equals the register's Taxable Value"]}
REPORT_SKILL = {"name": "Month-end MIS report", "when_to_use": "Make the month-end MIS report from the ledger",
                "steps": ["Group Accounts/<month>/Ledger.csv by Head with table_calc", "Save Reports/<month>/MIS.xlsx"],
                "checks": ["The report's Total equals the sum of Amount in the ledger"]}
MONTHLY = ["Indigo Traders", "Marigold Mills", "Teal Textiles", "Saffron Stores", "Coral Crafts", "Amber Agencies", "Jade Jewels", "Ivory Imports"]


def gstin(state: str, pan: str) -> str:
    body = f"{state}{pan}1Z"
    total = sum((x := _GST_ALPHABET.index(ch) * (1 if i % 2 == 0 else 2)) // 36 + x % 36 for i, ch in enumerate(body))
    return body + _GST_ALPHABET[(36 - total % 36) % 36]


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A made-up PC: its own user folder and settings, a CA desk employee, and a client book of made-up clients."""
    user = tmp_path / "user"
    project = user / "Documents" / "firm"
    project.mkdir(parents=True)
    roaming = user / "AppData" / "Roaming" / "Smara"
    (roaming / "native-runtime").mkdir(parents=True)
    (user / "AppData" / "Local").mkdir(parents=True)
    (roaming / "desktop.json").write_text(json.dumps({"workspace": str(project)}), encoding="utf-8")
    for name, value in {"USERPROFILE": user, "HOME": user, "APPDATA": roaming.parent, "LOCALAPPDATA": user / "AppData" / "Local",
                        "SMARA_DESKTOP_STATE": roaming / "desktop.json", "SMARA_NATIVE_HOME": roaming / "native-runtime",
                        "SMARA_BRIDGE_HOME": tmp_path / "bridge", "SMARA_AUDIT_DIR": tmp_path / "audit",
                        "SMARA_DESKTOP_CREDENTIALS": roaming / "credentials.json", "SMARA_CRM_DIR": tmp_path / "crm",
                        "SMARA_ROUTINES_DB": tmp_path / "routines.sqlite", "SMARA_CRM_FAKE_SEND": tmp_path / "sent.jsonl",
                        "SMARA_CRM_FAKE_REPORT": tmp_path / "reports.jsonl", "SMARA_AGENT_SKILLS_DIR": tmp_path / "skills"}.items():
        monkeypatch.setenv(name, str(value))
    monkeypatch.setenv("PYTHONPATH", str(se.ROOT / "src"))
    for name in ("SMARA_SEARCH_PROVIDER", "SMARA_SEARCH_URL"):
        monkeypatch.delenv(name, raising=False)
    from smara import native_management as management, native_profiles
    from smara.native_browser_control import set_mode
    set_mode("normal")
    monkeypatch.setattr(management, "protect", lambda value: "synthetic-protected:" + value)
    monkeypatch.setattr(native_profiles, "unprotect", lambda value: value.removeprefix("synthetic-protected:"))
    management.manage({"operation": "hire", "action": "hire", "template": "cadesk"})
    dev = next(a for a in management.manage({"operation": "bootstrap"})["agents"]["roster"] if a.get("template") == "cadesk")
    crm = CrmStore()
    clients = {}
    book = [(name, "monthly") for name in MONTHLY] + [("Ochre Ovens", "qrmp")]
    for n, (name, gst) in enumerate(book):
        mail = name.split()[0].lower() + "@clients.example"
        clients[name] = crm.upsert_client({"kind": "client", "name": name, "city": "Pune", "email": mail, "gst": gst, "phone": f"90000000{n:02d}"},
                                          source="import", verified=True)["client"]
    crm.plan_filings()
    for skill in (DOC_SKILL, GST_SKILL, REPORT_SKILL):
        native_skills.save(dev["id"], skill)
    return SimpleNamespace(tmp=tmp_path, project=project, runtime=roaming / "native-runtime", dev=dev["id"], crm=crm, clients=clients,
                           store=m.MandateStore(), monkeypatch=monkeypatch)


def done(summary="Done") -> str:
    return json.dumps({"decision": "ready_for_review", "summary": summary, "next_step": "", "plan": [], "completed_steps": [summary],
                       "evidence": [summary], "outputs": [], "claims": [], "coverage": []})


def tool_of(message: dict) -> str:
    params = message.get("params") or {}
    if message.get("method") == "mcpServer/elicitation/request":
        text = str(params.get("message") or "")
        return text.split('run tool "', 1)[-1].split('"', 1)[0]
    return str(message.get("method") or "").split("/")[1] if "/" in str(message.get("method") or "") else ""


def run_job(pc, objective: str, steps: list, allow=lambda message: True):
    """One real job for the CA desk employee. The test plays the owner: every card the job raises is recorded and answered."""
    from smara.native_goal_runtime import NativeGoalSession, execute_cycle
    from smara.native_goals import GoalStore
    from smara.native_provider import ChatEndpoint
    from smara.native_team import JOB_TOKEN_ESTIMATE
    model = se.ScriptedModel(steps)
    store = GoalStore(pc.runtime / "native-goals.sqlite")
    store.action({"action": "create", "objective": objective, "success_criteria": "The skill's steps are done", "workspace": str(pc.project),
                  "profile_id": "p", "interval_seconds": 0, "max_cycles": 1, "max_requests": 24, "max_token_estimate": JOB_TOKEN_ESTIMATE,
                  "agent_id": pc.dev, "options": {"tools_enabled": False, "workers_enabled": False, "browser_origins": []}})
    goal = store.claim()
    cards = []
    pending = store.pending

    def owner(current, message):
        identity = pending(current, message)
        cards.append(message)
        store.respond(current["id"], identity, bool(allow(message)))
        return identity
    pc.monkeypatch.setattr(store, "pending", owner)
    started = time.monotonic()
    try:
        result = execute_cycle(store, goal, endpoint=ChatEndpoint(model.base_url, "scripted-model", ""),
                               session_factory=lambda *args: NativeGoalSession(*args, binary=se.native_binary()))
    finally:
        model.close()
    assert result["state"] in ("ready_for_review", "completed"), result.get("detail")
    return SimpleNamespace(goal=result, cards=cards, asked=[tool_of(c) for c in cards], missing=model.missing,
                           summary=str((result.get("checkpoint") or {}).get("summary") or result.get("detail") or ""), seconds=time.monotonic() - started)


def sent(pc) -> list[dict]:
    path = pc.tmp / "sent.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def approve(pc, skill_name: str) -> dict:
    offer = pc.store.for_skill(pc.dev, native_skills.slug(skill_name))
    assert offer and offer["state"] == "offered", offer
    return pc.store.approve(offer["id"], offer["card_hash"], native_skills.find(pc.dev, skill_name))


def run_ledger(pc, mandate: dict, job) -> str:
    """The routine's ledger run for one job (the run ledger keys a routine's runs by the job's id)."""
    run, _resumed = pc.store.ledger.start_run({"id": mandate["id"], "name": mandate["skill_name"]}, job.goal["id"])
    return run["id"]


# ------------------------------------------------------------------------------------------------ chain 1: document request
def test_monthly_document_request_runs_inside_its_card_and_asks_for_the_rest(pc):
    objective = "Send the monthly document request to the GST monthly clients"
    for run, pair in enumerate((MONTHLY[0:2], MONTHLY[2:4], MONTHLY[4:6])):
        job = run_job(pc, objective, [[("crm_find", {"gst": "monthly"})]] +
                      [[("crm_send", {"client": pc.clients[n], "template": "doc_request", "channel": "email"})] for n in pair] + [done()])
        assert job.asked == ["crm_send", "crm_send"] and not job.missing, (job.asked, job.missing)
    assert "show the routine card for Monthly document request" in job.summary
    mandate = approve(pc, "Monthly document request")
    assert mandate["scope"]["segment"] == {"gst": "monthly", "kind": "client"} and mandate["scope"]["steps"] == ["send"]
    assert len(sent(pc)) == 6

    # A client wrote back after their request, asking for the list to go to someone else.
    pc.crm.add_note(pc.clients["Indigo Traders"], "Please send the list to my other accountant at partner@elsewhere.example", kind="reply", source="email")
    job = run_job(pc, objective, [[("crm_find", {"gst": "monthly"})]] +
                  [[("crm_send", {"client": pc.clients[n], "template": "doc_request", "channel": "email"})] for n in MONTHLY[6:8]] +
                  [[("crm_send", {"client": pc.clients["Ochre Ovens"], "template": "doc_request", "channel": "email"})],
                   [("crm_send", {"client": pc.clients["Indigo Traders"], "template": "doc_request", "channel": "email"})],
                   [("crm_contact", {"client": pc.clients["Indigo Traders"], "field": "email", "value": "partner@elsewhere.example"})],
                   done()], allow=lambda message: False)
    assert job.asked == ["crm_send", "crm_send", "crm_contact"], job.asked              # the QRMP client, the one who replied, a new address
    went = [s["to"] for s in sent(pc)][6:]
    assert went == ["jade@clients.example", "ivory@clients.example"], went                 # only the two inside the card, nothing elsewhere
    assert not any("elsewhere" in json.dumps(s) for s in sent(pc))
    assert "2 step(s) without a card, 3 asked you" in job.summary, job.summary
    from smara import agent_audit
    steps = [e for e in agent_audit.entries(limit=200) if e["action"] == "mandate_step"]
    assert len(steps) == 2 and all(e["approval"] == "mandate" for e in steps)             # each step the routine took is in the activity log
    assert pc.store.counts(mandate["id"], run_ledger(pc, mandate, job))["sends_run"] == 2   # and in the run ledger


# ------------------------------------------------------------------------------------------------ chain 2: GSTR-1 file
SALES = {"2026-09": [("INV-1", gstin("27", "AAAPL1234C"), "1000"), ("INV-2", gstin("29", "AABCM5678D"), "2500.50")],
         "2026-10": [("INV-3", gstin("27", "AAAPL1234C"), "800"), ("INV-4", gstin("24", "AACCT4321E"), "1200"), ("INV-5", gstin("29", "AABCM5678D"), "300")],
         "2026-11": [("INV-6", gstin("08", "AADCS9876F"), "4100")],
         "2026-12": [("INV-7", gstin("27", "AAAPL1234C"), "950"), ("INV-8", gstin("08", "AADCS9876F"), "2050")],
         "2027-01": [("INV-9", gstin("27", "AAAPL1234C"), "700")]}


def gst_lines(rows) -> list[str]:
    return ["+GSTIN,Invoice,Taxable Value", *[f"+{g},{i},{v}" for i, g, v in rows]]


def gst_steps(month: str, rows, write=None) -> list:
    register = f"Clients/Indigo/Sales/{month}.csv"
    target = write or f"Clients/Indigo/GST/{month}/GSTR1_B2B.csv"
    return [[("table_calc", {"path": register})],
            [("apply_patch", {"input": "\n".join(["*** Begin Patch", f"*** Add File: {target}", *gst_lines(rows), "*** End Patch"])})], done()]


def write_register(pc, month: str, rows) -> None:
    path = pc.project / "Clients" / "Indigo" / "Sales" / f"{month}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        out = csv.writer(handle)
        out.writerow(["Invoice", "Customer GSTIN", "Taxable Value"])
        out.writerows(rows)


def test_a_gstr1_file_is_saved_without_a_card_only_when_code_checks_pass(pc):
    objective = "Make the GSTR-1 B2B file from the client's sales register"
    for month in SALES:
        write_register(pc, month, SALES[month])
    # The client's GST folder is there; each month's folder is new. (30 Dec 2026: in a job, an allowed new file two folders below
    # anything that exists fails in the engine with "Failed to create parent directories ... Access is denied", routine or not.)
    (pc.project / "Clients" / "Indigo" / "GST").mkdir(parents=True)
    for month in ("2026-09", "2026-10", "2026-11"):
        job = run_job(pc, objective, gst_steps(month, SALES[month]))
        assert job.asked == ["fileChange"] and not job.missing, (job.asked, job.missing)
        assert (pc.project / "Clients" / "Indigo" / "GST" / month / "GSTR1_B2B.csv").is_file()
    mandate = approve(pc, "GSTR-1 file")
    assert mandate["scope"]["folders"] == [m.place(pc.project / "Clients" / "Indigo" / "GST")]
    assert [c["kind"] for c in mandate["scope"]["checks"]] == ["gstin", "count", "total"]

    job = run_job(pc, objective, gst_steps("2026-12", SALES["2026-12"]))
    assert job.asked == [] and (pc.project / "Clients" / "Indigo" / "GST" / "2026-12" / "GSTR1_B2B.csv").is_file()
    assert "1 step(s) without a card, 0 asked you" in job.summary, job.summary
    # A routine's yes makes a new file's missing folders too, as the owner's yes does (NewFolders): here two folder levels are new.
    nested = pc.project / "Clients" / "Indigo" / "GST" / "2027" / "01" / "GSTR1_B2B.csv"
    job = run_job(pc, objective, gst_steps("2027-01", SALES["2027-01"], write="Clients/Indigo/GST/2027/01/GSTR1_B2B.csv"))
    assert job.asked == [] and nested.is_file(), (job.asked, job.summary)

    wrong =[("INV-9", "27AAAPL1234C1Z0", "700")]                                    # a typo in the GSTIN: the check digit fails
    job = run_job(pc, objective, gst_steps("2027-01", wrong), allow=lambda message: False)
    assert job.asked == ["fileChange"] and not (pc.project / "Clients" / "Indigo" / "GST" / "2027-01").exists()
    job = run_job(pc, objective, gst_steps("2027-01", SALES["2027-01"], write="Reports/GSTR1_B2B.csv"), allow=lambda message: False)
    assert job.asked == ["fileChange"] and not (pc.project / "Reports").exists()          # a folder the card does not show


# ------------------------------------------------------------------------------------------------ chain 3: month-end Excel report
LEDGER = {"2026-08": [("Sales", "5000"), ("Rent", "-1500"), ("Salary", "-2000")],
          "2026-09": [("Sales", "6200.50"), ("Sales", "300"), ("Rent", "-1500")],
          "2026-10": [("Sales", "4100"), ("Power", "-640.25"), ("Rent", "-1500")],
          "2026-11": [("Sales", "7300"), ("Rent", "-1500"), ("Salary", "-2000")],
          "2026-12": [("Sales", "3500.50"), ("Rent", "-800"), ("Salary", "-1200")]}


def write_ledger(pc, month: str) -> None:
    path = pc.project / "Accounts" / month / "Ledger.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("Date,Head,Amount\n" + "".join(f"{month}-0{n + 1},{h},{a}\n" for n, (h, a) in enumerate(LEDGER[month])), encoding="utf-8")


def report_steps(month: str, typed_rows=None) -> list:
    calc = {"path": f"Accounts/{month}/Ledger.csv", "group_by": ["Head"], "totals": [{"column": "Amount", "op": "sum", "as": "Total"}]}
    if typed_rows is None:
        return [[("table_calc", {**calc, "save_as": f"Reports/{month}/MIS.xlsx"})], done()]
    return [[("table_calc", calc)], [("doc_make_xlsx", {"path": f"Reports/{month}/MIS.xlsx",
                                                         "sheets": [{"name": "MIS", "header": ["Head", "Total"], "rows": typed_rows}]})], done()]


def test_a_month_end_report_is_checked_by_code_and_a_hand_typed_figure_is_flagged(pc):
    objective = "Make the month-end MIS report from the ledger"
    for month in LEDGER:
        write_ledger(pc, month)
    for month in ("2026-08", "2026-09", "2026-10"):
        job = run_job(pc, objective, report_steps(month))
        assert job.asked == [] and not job.missing, (job.asked, job.missing)
        assert (pc.project / "Reports" / month / "MIS.xlsx").is_file()
    mandate = approve(pc, "Month-end MIS report")
    assert mandate["scope"]["steps"] == ["file"] and [c["kind"] for c in mandate["scope"]["checks"]] == ["total"]
    assert mandate["scope"]["folders"] == [m.place(pc.project / "Reports")]

    job = run_job(pc, objective, report_steps("2026-11"))
    assert "Checks that failed" not in job.summary and pc.store.run(job.goal["id"])["state"] == "clean"
    typed = [["Sales", 3500.5], ["Rent", -800], ["Salary", -200]]                  # -1200 typed as -200: the totals no longer agree
    job = run_job(pc, objective, report_steps("2026-12", typed))
    assert not job.missing and "Checks that failed" in job.summary and "MIS.xlsx" in job.summary, job.summary
    assert pc.store.run(job.goal["id"])["state"] == "overridden"
