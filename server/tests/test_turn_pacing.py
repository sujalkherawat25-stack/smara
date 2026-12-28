"""How a turn is paced: how hard each step thinks, what the owner is told while a long task runs, and when a long task gets more
steps. Offline: plain message lists, no model and no database."""
import json
from types import SimpleNamespace

from src import agent_loop as al


def owner(text):
    return {"role": "user", "content": text}


def called(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": f"c{name}{len(json.dumps(args))}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def result(payload):
    return {"role": "tool", "tool_call_id": "x", "content": json.dumps(payload)}


SYSTEM = {"role": "system", "content": "you are Smara"}


def test_a_plain_step_uses_the_server_default():
    assert al.effort_for([SYSTEM, owner("Ravi ka kitna baaki hai?")]) is None


def test_law_and_accounting_think_at_max():
    assert al.effort_for([SYSTEM, owner("Is share application money a liability in the balance sheet?")]) == "max"


def test_a_long_many_part_request_plans_at_medium_then_drops_back():
    ask = owner("Please do these:\n1. reconcile GST\n2. make the BRS\n3. check TDS on the payments\n4. send me one summary")
    assert al.effort_for([SYSTEM, ask]) == "medium"
    later = [SYSTEM, ask, called("gst_reconcile", books_file_ref="a", gstr2b_file_ref="b"), result({"summary_lines": ["ok"]})]
    assert al.effort_for(later) is None


def test_one_problem_in_the_turn_raises_it_to_medium_two_to_high():
    msgs = [SYSTEM, owner("reconcile these two files"), called("gst_reconcile", books_file_ref="a", gstr2b_file_ref="b"),
            result({"question": "Which column is the invoice number?"})]
    assert al.trouble(msgs) == 1 and al.effort_for(msgs) == "medium"
    msgs += [called("run_python", code="x"), result({"error": "KeyError: 'GSTIN'"})]
    assert al.trouble(msgs) == 2 and al.effort_for(msgs) == "high"


def test_problems_from_an_earlier_turn_do_not_count():
    msgs = [SYSTEM, owner("first"), called("run_python", code="x"), result({"error": "boom"}), result({"error": "boom"}),
            {"role": "assistant", "content": "done"}, owner("thanks, now Ravi ka balance?")]
    assert al.trouble(msgs) == 0 and al.effort_for(msgs) is None


def test_the_owner_saying_an_answer_is_wrong_thinks_harder():
    before = [SYSTEM, owner("total kitna hai?"), {"role": "assistant", "content": "Total is Rs 4,20,000."}]
    assert al.effort_for(before + [owner("ye galat hai, dobara check karo")]) == "high"
    assert al.effort_for(before + [owner("That total is wrong")]) == "high"
    assert al.effort_for([SYSTEM, owner("find the wrong entries in my sales register")]) is None    # a task, not a correction


def test_a_task_making_progress_gets_more_steps_a_looping_one_does_not():
    msgs = [SYSTEM, owner("go through all 12 months")]
    for month in range(20):
        msgs += [called("query_spreadsheet", file_ref="f", month=month), result({"rows": [month]})]
    assert al.still_progressing(msgs)
    same = [SYSTEM, owner("go")] + [called("query_ledger_sql", sql="select 1"), result({"rows": []})] * 20
    assert not al.still_progressing(same)
    failing = [SYSTEM, owner("go")]
    for i in range(20):
        failing += [called("run_python", code=str(i)), result({"error": "SyntaxError"})]
    assert not al.still_progressing(failing)
    told = msgs + [owner("[system note] You have made this exact call 3 times with the same result.")]
    assert not al.still_progressing(told)


def test_the_progress_note_says_what_is_done_and_what_is_happening_now():
    act = {"now": "gst_reconcile", "done": ["read_attachment", "read_attachment", "get_current_time"]}
    text = al.progress_text(act, "english", 1)
    assert text == "Still on it 👀 I read your file, now matching your books with GSTR-2B"
    assert "File padh li, ab books aur GSTR-2B mila rahi hoon" in al.progress_text(act, "hinglish", 1)
    assert "अब आपकी बुक्स और GSTR-2B मिला रही हूँ" in al.progress_text(act, "hindi", 1)
    # the same kind of work again: said once, not "looked it up, now looking it up"
    assert al.progress_text({"now": "browse", "done": ["browse"]}, "english", 1) == "Still on it 👀 Looking it up on the web"
    # nor two ways of the same web work (seen live: "I searched the web, now looking it up on the web")
    assert al.progress_text({"now": "browse", "done": ["web_search"]}, "english", 1) == "Still on it 👀 Looking it up on the web"
    assert al.progress_text({"now": "browse", "done": ["browser_step"]}, "english", 1) == \
        "Still on it 👀 I worked on the website, now looking it up on the web"
    assert "now putting it together" in al.progress_text({"now": None, "done": ["run_python"]}, "english", 2)
    assert al.progress_text(None, "gujarati", 0) == al.PROGRESS_NOTES[0]       # nothing done yet: the plain note


async def test_progress_notes_follow_the_work_and_never_repeat(monkeypatch):
    for k, v in (("PROGRESS_FIRST_S", 0), ("PROGRESS_EVERY_S", 0), ("PROGRESS_MAX", 4)):
        monkeypatch.setattr(al, k, v)
    sent, steps = [], iter([{"now": "read_attachment", "done": []}, {"now": "read_attachment", "done": []},
                            {"now": "bank_reconcile", "done": ["read_attachment"]}, {"now": None, "done": ["read_attachment", "bank_reconcile"]}])
    state = {}

    async def fake_send(app, tenant, payload, **kw):
        sent.append(payload["text"]["body"])
        return "whatsapp"

    def advance(*_):
        try:
            state.update(next(steps))
        except StopIteration:
            pass
        return state
    monkeypatch.setattr(al, "send_to_owner", fake_send)
    monkeypatch.setattr(al, "_ACTIVITY", SimpleNamespace(get=advance))
    await al._progress(None, {"channel": "whatsapp", "id": "s1"}, SimpleNamespace(owner_phone="919000000001"))
    assert len(sent) == len(set(sent)) == 3          # an unchanged state sends nothing new, however long it lasts
    assert "Reading your file" in sent[0]
    assert "I read your file, now matching the bank statement with your books" in sent[1]
    assert "I matched the bank statement with your books, now putting it together" in sent[2]


def test_a_message_sent_while_working_belongs_to_the_same_turn():
    msgs = [SYSTEM, owner("reconcile these"), called("gst_reconcile", books_file_ref="a", gstr2b_file_ref="b"),
            result({"question": "Which column is the invoice number?"}),
            owner("[sent while you were working] also check TDS after this")]
    assert al.trouble(msgs) == 1 and al.effort_for(msgs) == "medium"


def _gst_turn():
    call = called("gst_reconcile", books_file_ref="a", gstr2b_file_ref="b")
    tid = call["tool_calls"][0]["id"]
    return [owner("match these two"), call,
            {"role": "tool", "tool_call_id": tid, "content": json.dumps({"claimable_basis": "leaving out blocked credit under section 17(5)"})},
            {"role": "assistant", "content": "ITC at risk Rs 3,06,450. 5 invoices look like blocked credit under section 17(5)."}]


def test_a_section_quoted_from_a_report_tool_does_not_keep_thinking_at_max():
    msgs = [SYSTEM, *_gst_turn(), owner("which supplier should I chase first?")]
    assert not al.careful(msgs) and al.effort_for(msgs) is None
    own = [SYSTEM, owner("hi"), {"role": "assistant", "content": "Under section 185(2) the loan needs a special resolution."}, owner("ok, and?")]
    assert al.careful(own)                                   # Smara's own legal answer still does


def test_a_new_file_after_a_legal_answer_starts_fresh():
    legal = [SYSTEM, owner("hi"), {"role": "assistant", "content": "Under section 185(2) the loan needs a special resolution."}]
    assert not al.careful(legal + [owner("bank book [file_ref=local:abc:bank.xlsx]")])
    assert al.careful(legal + [owner("combine all the points in English")])


def test_what_a_report_tool_said_is_a_source_for_the_citation_check():
    msgs = [SYSTEM, *_gst_turn()[:3]]
    assert al.citation_check(msgs, "5 invoices look like blocked credit under section 17(5).") == ""
    assert al.ungrounded_specifics(msgs, "5 invoices look like blocked credit under section 17(5).") == ""


def test_a_due_reminder_is_paced_by_what_it_says_not_by_the_words_around_it():
    from src.agent import due_run
    short = owner(due_run.build("5 min baad 12:30 ki lecture: subject aur faculty batao", "", "Monday 12:25"))
    assert len(short["content"]) >= 350 and al.effort_for([SYSTEM, short]) is None
    long_job = owner(due_run.build("Please do these:\n1. reconcile GST\n2. make the BRS\n3. check TDS on the payments\n"
                                   "4. send me one summary", "", "Monday 09:00"))
    assert al.effort_for([SYSTEM, long_job]) == "medium"
