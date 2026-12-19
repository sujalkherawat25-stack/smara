"""The agent loop end to end with a scripted model: a report tool that is not sure asks, the owner answers, the tool runs again with
the answer; each step is graded for how hard to think; a long task that keeps making progress gets more steps. Reuses the doubles
from test_agent_db."""
import json

from test_agent_db import OWNER, ScriptLLM, attached_ref, call, env, one, owner, owner_file_bytes, say  # noqa: F401

from src.agent_loop import MAX_STEPS
from src.box.gstin import checksum_char
from src.ingest.dispatch import dispatch
from src.ingest.payload import InboundMessage

HEADER = "Date,,Party,GSTIN,Place of Supply,Taxable,Rate,IGST,CGST,SGST,Total"       # column B holds the invoice numbers, unnamed
GSTIN = [f"08ABCDE{i:04d}F1Z" + checksum_char(f"08ABCDE{i:04d}F1Z") for i in range(13)]       # made up, with a valid check digit
SALES = "\n".join([HEADER] + [f"0{1 + i % 9}/10/2026,S-{100 + i},Party {i},{GSTIN[i]},Rajasthan,{1000 * i},18,0,"
                              f"{90 * i:.2f},{90 * i:.2f},{1180 * i:.2f}" for i in range(1, 13)]).encode()


class GradedLLM(ScriptLLM):
    """Also records the effort each step was asked to think at."""

    def __init__(self, *steps):
        super().__init__(*steps)
        self.efforts = []

    async def chat(self, messages, tools, allow_fallback=True, **kw):
        self.efforts.append(kw.get("effort"))
        return await super().chat(messages, tools, allow_fallback, **kw)


async def test_a_tool_that_is_not_sure_asks_and_runs_again_with_the_owners_answer(env, monkeypatch):
    owner_file_bytes(monkeypatch, SALES, "text/csv")
    question = "Column B has no name (e.g. S-101). Is that the invoice number?"
    llm = env.app.state.llm = GradedLLM(
        lambda m: call("audit_gst_register", file_ref=attached_ref(m), report=False),
        say(question),
        lambda m: call("audit_gst_register", file_ref=attached_ref(m), report=False, columns={"invoice": "B"}),
        say("I checked all 12 invoices; nothing is wrong."))
    await dispatch(env.app, InboundMessage(wamid="a1", sender=OWNER, kind="document", media_id="M1", filename="sales.csv",
                                           caption="check my sales register"))
    asked = llm.last_tool_result(1)
    assert "invoice number" in asked["question"] and "columns=" in asked["next"]
    assert any(c.startswith("B: (no name) (e.g. S-101") for c in asked["columns_in_file"])
    assert env.app.state.wa.sent[-1]["text"]["body"] == question
    assert llm.efforts[:2] == [None, "medium"]            # the step after the tool asked thinks harder

    await dispatch(env.app, owner("a2", "haan, B mein invoice number hai"))
    done = llm.last_tool_result(3)
    assert "question" not in done and done["rows_checked"] == 12
    assert "I checked all 12 invoices" in env.app.state.wa.sent[-1]["text"]["body"]
    assert llm.efforts[2] is None                          # a new turn starts back at the default


async def test_a_long_task_that_keeps_making_progress_is_not_cut_off_at_the_budget(env):
    steps = [call("query_ledger_sql", sql=f"select {i}") for i in range(MAX_STEPS + 5)]
    env.app.state.llm = ScriptLLM(*steps, say("All the checks are done."))
    await dispatch(env.app, owner("b1", "check every month one by one"))
    s = await one(env.pool, "select status, steps from agent_sessions")
    assert s == {"status": "DONE", "steps": MAX_STEPS + 6}
    assert env.app.state.wa.sent[-1]["text"]["body"] == "All the checks are done."


async def test_a_message_that_crossed_with_the_question_is_not_taken_as_the_answer(env, monkeypatch):
    """Seen live: the owner's own request arrived two seconds after Smara's question, and the model passed column A as if they
    had said so. The tool now hands the question back until the owner actually answers."""
    owner_file_bytes(monkeypatch, SALES, "text/csv")
    question = "Column B has no name (e.g. S-101). Is that the invoice number?"
    llm = env.app.state.llm = ScriptLLM(
        lambda m: call("audit_gst_register", file_ref=attached_ref(m), report=False),
        say(question),
        lambda m: call("audit_gst_register", file_ref=attached_ref(m), report=False, columns={"invoice": "B"}),
        say(question),
        lambda m: call("audit_gst_register", file_ref=attached_ref(m), report=False, columns={"invoice": "B"}),
        say("I checked all 12 invoices; nothing is wrong."))
    await dispatch(env.app, InboundMessage(wamid="c1", sender=OWNER, kind="document", media_id="M1", filename="sales.csv"))
    await dispatch(env.app, owner("c2", "check my sales register for gst mistakes"))
    held = llm.last_tool_result(3)
    assert "not_answered" in held and "rows_checked" not in held and "invoice number" in held["question"]
    await dispatch(env.app, owner("c3", "haan, B"))
    assert llm.last_tool_result(5)["rows_checked"] == 12


SALES_NAMED = SALES.replace(b"Date,,Party", b"Date,Invoice,Party", 1)


async def test_the_same_report_is_not_sent_twice_unless_the_owner_asks(env, monkeypatch, tmp_path):
    """Seen live: 'make the BRS as on 31 Oct' right after the BRS sent the owner the same PDF and Excel a second time."""
    from src.box.sandbox import Sandbox
    env.app.state.sandbox = Sandbox(str(tmp_path), "local")
    owner_file_bytes(monkeypatch, SALES_NAMED, "text/csv")

    async def pdf(app, ctx, args):          # CI has no PDF renderer; a small real file in the same sandbox stands in for the report
        out = await app.state.sandbox.run("open('out/Register_audit.pdf', 'wb').write(b'%PDF-1.4 test')\nRESULT = {}", {}, timeout_s=60)
        ref = f"sandbox:{out['job_id']}:Register_audit.pdf"
        return {"file_ref": ref, "filename": "Register_audit.pdf", "_new_files": [ref]}
    from src.agent import documents
    monkeypatch.setattr(documents, "make_document", pdf)
    audit = lambda m: call("audit_gst_register", file_ref=attached_ref(m), report=True, send=True)  # noqa: E731
    llm = env.app.state.llm = ScriptLLM(
        audit, say("Done, the PDF and Excel are with you."),
        audit, say("Those are the files I sent a moment ago."),
        lambda m: call("audit_gst_register", file_ref=attached_ref(m), report=True, send=True, resend=True), say("Sent again."),
        lambda m: call("send_file_to_owner", file_ref=sent_pdf(m)), say("That is the PDF you already have."))

    def sent_pdf(messages):
        refs = json.loads([x for x in messages if x["role"] == "tool"][-1]["content"])["file_refs"]
        return next(r for n, r in refs.items() if n.endswith(".pdf"))

    def documents():
        return [p for p in env.app.state.wa.sent if p.get("type") == "document"]

    await dispatch(env.app, InboundMessage(wamid="d1", sender=OWNER, kind="document", media_id="M1", filename="sales.csv",
                                           caption="audit my sales register"))
    first = llm.last_tool_result(1)
    assert len(first["files_sent_to_owner"]) == 2 and "already_sent" not in first
    sent = len(documents())
    assert sent == 2

    await dispatch(env.app, owner("d2", "make the audit report for the quarter"))
    again = llm.last_tool_result(3)
    assert "already_sent" in again and "were already sent" in again["already_sent"] and len(documents()) == sent

    await dispatch(env.app, owner("d3", "I can't find them, please send the files again"))
    resent = llm.last_tool_result(5)
    assert "already_sent" not in resent and len(resent["files_sent_to_owner"]) == 2 and len(documents()) == sent + 2

    await dispatch(env.app, owner("d4", "what was the second problem in that report?"))      # the model sends the same PDF itself
    direct = llm.last_tool_result(7)
    assert direct["sent"] is False and "already sent" in direct["already_sent"] and len(documents()) == sent + 2
