"""The client desk against the real engine: its tools reach only the client desk employee's chats, a send shows the owner the
exact message and address from the client book, and nothing goes without the owner's yes. Made-up data only; messages go to a
file (SMARA_CRM_FAKE_SEND), never to anyone."""
from __future__ import annotations

import json

import pytest

from tests.scripted_engine import Engine, ScriptedModel, runnable

pytestmark = pytest.mark.skipif(not runnable(), reason="needs the built native engine")

DESK = {"mcp_servers.smara_crm.enabled": True}       # what native_hire.engine_config gives the client desk employee


def _env(tmp_path):
    return {"SMARA_CRM_DIR": str(tmp_path / "crm"), "SMARA_ROUTINES_DB": str(tmp_path / "routines.sqlite"),
            "SMARA_CRM_FAKE_SEND": str(tmp_path / "sent.jsonl"), "SMARA_CRM_FAKE_REPORT": str(tmp_path / "reports.jsonl")}


def _chat(engine: Engine, config: dict | None) -> None:
    params = {"cwd": str(engine.workspace), "approvalPolicy": "on-request"}
    if config:
        params["config"] = config
    engine.thread = engine.request("thread/start", params)["thread"]["id"]


def _offered(model: ScriptedModel) -> set[str]:
    return {item["function"]["name"].split("__")[-1] for item in model.requests[-1].get("tools", [])}


def test_only_the_client_desk_employee_gets_the_client_desk_tools(tmp_path):
    model = ScriptedModel(["Hello.", "Hello again."])
    with Engine(tmp_path, model, extra_env=_env(tmp_path)) as engine:
        engine.say("hi")
        assert not {"crm_find", "crm_send", "routine_learn"} & _offered(model)
        _chat(engine, DESK)
        engine.say("hi")
        assert {"crm_find", "crm_add", "crm_send", "crm_sweep", "routine_learn", "routine_approve"} <= _offered(model)
    model.close()


@pytest.mark.parametrize("owner", ["decline", "accept"])
def test_a_send_shows_the_exact_message_and_goes_only_after_yes(tmp_path, owner):
    add = {"name": "Kapoor Fabrics", "city": "Surat", "email": "accounts@kapoor-fabrics.example", "kind": "client", "language": "en"}
    model = ScriptedModel([[("crm_add", add)], "Added.", [("crm_invoice", {"client": "__CLIENT__", "number": "F-7", "date": "2026-10-01", "amount": 12000, "due": "2026-10-15"})],
                           "Recorded.", [("crm_send", {"client": "__CLIENT__", "template": "fee_reminder", "channel": "email"})], "Done."])
    with Engine(tmp_path, model, owner=owner, extra_env=_env(tmp_path)) as engine:
        _chat(engine, DESK)
        engine.say("add Kapoor Fabrics")
        from smara.crm_store import CrmStore
        client = CrmStore(tmp_path / "crm" / "crm.sqlite").find("Kapoor")[0]["id"]
        for step in model.steps:
            if isinstance(step, list):
                for _tool, arguments in step:
                    if arguments.get("client") == "__CLIENT__":
                        arguments["client"] = client
        engine.say("record their fee")
        engine.say("remind them")
        cards = [a for a in engine.asked("elicitation") if "crm_send" in json.dumps(a["params"])]
        assert len(cards) == 1, engine.approvals
        summary = cards[0]["params"]["_meta"]["smara_summary"]
        assert "accounts@kapoor-fabrics.example" in summary and "12,000" in summary and "F-7" in summary
        assert not [a for a in engine.asked("elicitation") if "crm_add" in json.dumps(a["params"]) or "crm_invoice" in json.dumps(a["params"])]
    model.close()
    sent = (tmp_path / "sent.jsonl").read_text(encoding="utf-8").splitlines() if (tmp_path / "sent.jsonl").exists() else []
    if owner == "accept":
        assert len(sent) == 1 and json.loads(sent[0])["to"] == "accounts@kapoor-fabrics.example"
    else:
        assert sent == []

