"""A refused tool call must not repeat forever. Found in the owner's Desktop chat on 1 Dec 2026: the model sent an empty
`justification` with every command, the runtime refused each one, and 275 refusals (234 in a row) burned about 23 million
input tokens before the owner stopped the turn."""
import json

import pytest

from smara.native_limits import LOOP_STOP, LOOP_WARN, refusal_loop, stop_refusal_loop
from smara.native_provider import response_tool, tidy_command_arguments

REFUSAL = ('`justification` requires an explicit `sandbox_permissions`; use `sandbox_permissions: "require_escalated"` for '
           'unsandboxed execution, or omit `justification`.')
MAPPING = {"exec_command": {"type": "function", "name": "exec_command", "namespace": None},
           "mcp__x__send": {"type": "function", "name": "send", "namespace": "mcp__x"}}


def sent(name, arguments):
    item = response_tool({"id": "c1", "function": {"name": name, "arguments": json.dumps(arguments)}}, dict(MAPPING))
    return json.loads(item["arguments"])


def test_an_empty_justification_never_reaches_the_command_tool():
    asked = {"cmd": "rg --files", "justification": "", "login": False}
    assert sent("exec_command", asked) == {"cmd": "rg --files", "login": False}
    assert sent("exec_command", {"cmd": "dir", "justification": "to look", "sandbox_permissions": ""}) == {"cmd": "dir"}
    assert sent("exec_command", {"cmd": "dir", "prefix_rule": []}) == {"cmd": "dir"}


def test_a_real_request_for_more_access_is_left_as_it_was():
    asked = {"cmd": "pip install x", "sandbox_permissions": "require_escalated", "justification": "May I install x?"}
    assert sent("exec_command", asked) == asked


def test_other_tools_keep_their_own_fields():
    assert sent("mcp__x__send", {"justification": ""}) == {"justification": ""}
    untouched = {"cmd": "dir"}
    assert tidy_command_arguments(untouched) is False and untouched == {"cmd": "dir"}


def history(*outputs):
    items = [{"role": "user", "content": "read my notes"}]
    for number, output in enumerate(outputs):
        items += [{"type": "function_call", "call_id": f"c{number}", "name": "exec_command", "arguments": "{}"},
                  {"type": "function_call_output", "call_id": f"c{number}", "output": output}]
    return {"input": items}


def run(request):
    payload, mapping = {"messages": [], "tools": [{"type": "function"}], "tool_choice": "auto"}, {"exec_command": {}}
    return stop_refusal_loop(request, payload, mapping), payload, mapping


def test_a_few_refusals_warn_and_many_take_the_tools_away():
    assert run(history(*[REFUSAL] * (LOOP_WARN - 1)))[0] == ""
    state, payload, mapping = run(history(*[REFUSAL] * LOOP_WARN))
    assert state == "warned" and "tools" in payload and mapping and "justification" in payload["messages"][-1]["content"]
    state, payload, mapping = run(history(*[REFUSAL] * LOOP_STOP))
    assert state == "stopped" and "tools" not in payload and "tool_choice" not in payload and not mapping
    assert "Do not say the task is done" in payload["messages"][-1]["content"]


def test_looking_in_between_does_not_hide_the_loop():
    refused = "Wall time: 0.02 seconds\nOutput:\nComputer call rejected: Refused: the agent never types into the address bar"
    outputs = []
    for number in range(LOOP_STOP):
        outputs += [[{"type": "input_text", "text": '{"observation_id": "abc123abc123"}'}], refused]
    assert run(history(*outputs))[0] == "stopped"


def test_success_failing_commands_and_a_new_owner_message_reset_it():
    assert refusal_loop(history(*[REFUSAL] * 8, "Process exited with code 0\nOutput: notes")["input"]) == (0, "")
    failing_test = "Chunk ID: 1 Process exited with code 1 Output: 2 failed"
    assert run(history(*[failing_test] * 9))[0] == ""                        # a failing command is normal work
    after = history(*[REFUSAL] * 8)
    after["input"].append({"role": "user", "content": "try something else"})
    assert run(after)[0] == ""
