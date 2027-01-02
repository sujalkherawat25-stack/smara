"""The relay's check on amounts in an answer that nothing read gave (native_figures). Synthetic streams, made-up shop data."""
import json
from contextlib import contextmanager
from types import SimpleNamespace

from smara import native_figures
from smara.native_provider import ChatEndpoint, ResponsesAdapter

DAY_BOOK = ("Date,Voucher Type,Voucher No,Party,Taxable INR,GST INR,Total INR,Status\n"
            "31-12-2026,Sales,MA/2026/231,Made-up Traders,85000,4250,89250,\n"
            "31-12-2026,Sales,MA/2026/232,Made-up Mills,120000,6000,126000,\n"
            "31-12-2026,Sales,MA/2026/233,Cash Counter,12000,600,12600,\n"
            "31-12-2026,Sales,MA/2026/234,Made-up Foods,140000,7000,147000,\n"
            "31-12-2026,Credit Note,CN/2026/09,Made-up Agro,-10000,-500,-10500,")


def request(*turn, before=()):
    return {"input": [*before, {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Give me my morning brief"}]},
                      *turn]}


def read(output, name="exec_command", call="c1"):
    return [{"type": "function_call", "name": name, "arguments": "{}", "call_id": call},
            {"type": "function_call_output", "call_id": call, "output": output}]


def test_an_answer_is_held_in_a_turn_that_read_amounts_whatever_tools_it_used():
    known = native_figures.hold(request(*read(DAY_BOOK)))
    assert known is not None
    # The day book's own figures are fine; the sums typed in the brief are not (3,64,350 is right, 3,63,350 was written).
    answer = "Sales: ₹3,47,000 without GST, ₹3,63,350 with GST. Biggest bill Made-up Foods ₹1,47,000 (MA/2026/234), 31 Dec 2026."
    assert native_figures.unsupported(answer, known) == ["3,47,000", "3,63,350"]
    # 2 Jan 2027: the brief took its sums from table_calc and then worked one more out by hand, wrongly; that one is checked too.
    calculated = native_figures.hold(request(*read(DAY_BOOK), *read('{"rows": [[347000, 364350]]}', name="table_calc", call="c2")))
    assert calculated is not None
    answer = "With GST ₹3,64,350 (₹3,47,000 before GST); less the ₹10,500 credit note that is ₹3,53,850."
    assert native_figures.unsupported(answer, calculated) == ["3,53,850"]           # quoted results pass, the hand sum does not
    assert native_figures.hold(request(*read("Narmada Agro paid 60,000 on 31 Dec"))) is None   # too few amounts read to check
    earlier = read(DAY_BOOK, call="old")                                                # an earlier turn's reads do not make this one held
    assert native_figures.hold(request(before=earlier)) is None


def test_the_owners_own_figures_and_earlier_results_count_as_given():
    before = [{"type": "message", "role": "user", "content": "My rent is Rs 45,000 a month"}, *read('{"total": 812345}', call="old")]
    known = native_figures.hold(request(*read(DAY_BOOK), before=before))
    assert native_figures.unsupported("Rent ₹45,000 and the total ₹8,12,345; sales ₹89,250", known) == []


def stream(*chunks):
    lines = ["data: " + json.dumps(chunk) for chunk in chunks] + ["data: [DONE]"]
    return SimpleNamespace(status_code=200, iter_lines=lambda: iter(lines))


def text(words, tokens=(100, 20)):
    return stream({"choices": [{"delta": {"content": words}, "finish_reason": "stop"}]},
                  {"choices": [], "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1], "total_tokens": sum(tokens)}})


def adapter_with(*answers):
    sent = []

    @contextmanager
    def fake(method, url, headers=None, json=None):
        sent.append(json)
        answer = answers[len(sent) - 1]
        if isinstance(answer, Exception):
            raise answer
        yield answer
    adapter = ResponsesAdapter(ChatEndpoint("http://127.0.0.1", "test", ""))
    adapter.client.close()
    adapter.client = SimpleNamespace(stream=fake, close=lambda: None)
    return adapter, sent


def run(adapter, first, known, mapping=None):
    events = []
    handler = SimpleNamespace(_event=events.append)
    payload = {"messages": [{"role": "user", "content": "Give me my morning brief"}], "tools": []}
    response = adapter._stream(first, handler, mapping or {}, hold=known)
    if "recheck" in response:
        response = adapter._recheck(payload, response, handler, mapping or {})
    return events, response


def test_a_made_up_sum_never_reaches_the_owner_and_the_model_is_sent_back_once_naming_it():
    known = native_figures.hold(request(*read(DAY_BOOK)))
    call = stream({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call-1", "function": {"name": "mcp__smara_docs__table_calc", "arguments": "{}"}}]},
                                "finish_reason": "tool_calls"}]},
                  {"choices": [], "usage": {"prompt_tokens": 150, "completion_tokens": 10, "total_tokens": 160}})
    adapter, sent = adapter_with(call)
    with adapter:
        events, response = run(adapter, text("With GST: ₹3,63,350"), known, {"mcp__smara_docs__table_calc": {"type": "function", "name": "table_calc", "namespace": "mcp__smara_docs"}})
    assert not [e for e in events if e["type"] == "response.output_text.delta"]              # the held answer was never shown
    assert [e["type"] for e in events].count("response.created") == 1
    note = sent[0]["messages"][-1]["content"]
    assert sent[0]["messages"][-2] == {"role": "assistant", "content": "With GST: ₹3,63,350"}
    assert "3,63,350" in note and "table_calc" in note
    assert response["output"][0]["type"] == "function_call" and response["output"][0]["name"] == "table_calc"
    assert response["usage"]["total_tokens"] == 120 + 160                                      # both calls are counted


def test_an_answer_whose_amounts_were_all_read_goes_out_whole_and_nothing_is_asked_again():
    known = native_figures.hold(request(*read(DAY_BOOK)))
    adapter, sent = adapter_with()
    with adapter:
        events, response = run(adapter, text("Made-up Foods bought ₹1,47,000; cash sales ₹12,600."), known)
    assert sent == []
    assert "".join(e["delta"] for e in events if e["type"] == "response.output_text.delta") == "Made-up Foods bought ₹1,47,000; cash sales ₹12,600."
    assert response["status"] == "completed" and response["usage"]["total_tokens"] == 120


def test_if_the_recheck_cannot_start_the_held_answer_still_goes_out():
    known = native_figures.hold(request(*read(DAY_BOOK)))
    adapter, sent = adapter_with(ConnectionError("offline"))
    with adapter:
        events, response = run(adapter, text("With GST: ₹3,63,350"), known)
    assert len(sent) == 1
    assert "".join(e["delta"] for e in events if e["type"] == "response.output_text.delta") == "With GST: ₹3,63,350"
    assert response["status"] == "completed" and response["usage"]["total_tokens"] == 120


def test_a_turn_that_is_not_held_streams_as_it_comes():
    adapter, sent = adapter_with()
    with adapter:
        events, _ = run(adapter, stream({"choices": [{"delta": {"content": "₹9,99,999 "}}]},
                                        {"choices": [{"delta": {"content": "made up"}, "finish_reason": "stop"}]}), None)
    assert [e["delta"] for e in events if e["type"] == "response.output_text.delta"] == ["₹9,99,999 ", "made up"] and sent == []


def test_the_held_draft_stays_in_front_of_the_model_for_the_rest_of_the_turn_and_no_longer():
    from smara.native_provider import translate_request
    kept = native_figures.Kept()
    response = {"output": [{"type": "function_call", "call_id": "call-9", "name": "table_calc", "arguments": "{}"}]}
    kept.keep("chat-1", "Overdue after the 31 Dec payments: ₹1,94,650", "Automatic check, not from the owner: ...", response)
    follow = request(*read(DAY_BOOK), {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Working them out."}]},
                     *read('{"rows": [[194650]]}', name="table_calc", call="call-9"))
    payload, _ = translate_request(follow, "test")
    assert kept.put_back("chat-1", follow, payload["messages"])
    roles = [(m["role"], native_figures._text(m.get("content"))[:20], bool(m.get("tool_calls"))) for m in payload["messages"]]
    at = roles.index(("assistant", "Overdue after the 31", False))
    assert roles[at + 1][0] == "system" and roles[at + 2] == ("assistant", "Working them out.", False) and roles[at + 3][2]
    assert not kept.put_back("chat-2", follow, translate_request(follow, "test")[0]["messages"])     # another chat is untouched
    later = {"input": [*follow["input"], {"type": "message", "role": "user", "content": "thanks"}]}
    assert not kept.put_back("chat-1", later, translate_request(later, "test")[0]["messages"]) and "chat-1" not in kept.by_thread
