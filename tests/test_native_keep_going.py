"""A task that nears the end of its work allowance writes up what it found, waits for one tap, and goes on from the notes."""
import json

import pytest

from smara.native_goals import ALLOWANCE_DETAIL, CEILING_BYTES, MORE_BYTES, MORE_CYCLES, MORE_REQUESTS, GoalStore
from smara.native_goal_runtime import checkpoint_needed, execute_cycle
from smara.native_provider import ChatEndpoint

ENGINE_WORDS = ("token", "inference", "budget", "estimate", "request", "cycle")


def create(store, root, **kwargs):
    return store.action({"action": "create", "objective": "Find the showtimes", "success_criteria": "A list",
                         "workspace": str(root), "profile_id": "synthetic", "interval_seconds": 0, **kwargs})


def notes(**kwargs):
    return {"decision": "continue", "summary": "Hall A 7pm Rs 300\nHall B 9pm Rs 250\nLeft to check: Hall C",
            "next_step": "Check Hall C", "plan": ["Hall C"], "completed_steps": ["Read the listing page"],
            "evidence": ["https://example.test/listing"], "outputs": [], **kwargs}


def test_the_text_the_owner_reads_has_no_engine_words():
    assert not [word for word in ENGINE_WORDS if word in ALLOWANCE_DETAIL.lower()]
    assert "Keep going" in ALLOWANCE_DETAIL


def test_it_writes_up_while_there_is_still_room_not_after_the_cap(tmp_path):
    store = GoalStore(tmp_path / "goals.sqlite")
    identity = create(store, tmp_path, max_token_estimate=1_000_000)
    goal = store.claim()
    store.reserve(goal, 200_000)                                  # one step of 200 KB: 800 KB left
    assert not checkpoint_needed(store, identity, "root", "root", 200_000)      # room for a step, the write-up and a retry
    store.reserve(goal, 200_000)                                  # 600 KB left: one more step would leave too little to write up
    assert checkpoint_needed(store, identity, "root", "root", 200_000)
    assert not checkpoint_needed(store, identity, "root", "worker", 200_000)    # only the owning thread writes up


def test_a_write_up_pauses_the_task_with_one_plain_tap_and_one_tap_goes_on(tmp_path):
    store = GoalStore(tmp_path / "goals.sqlite")
    identity = create(store, tmp_path, max_token_estimate=1_000_000, max_requests=30, max_cycles=3)
    goal = store.claim()
    for _ in range(4):
        store.reserve(goal, 200_000)
    store.finish(goal, notes(notes=True), "queued", "x", allowance=True)
    paused = store.get(identity)
    assert paused["state"] == "paused" and paused["detail"] == ALLOWANCE_DETAIL and paused["needs_more"]
    assert paused["checkpoint"]["summary"].startswith("Hall A")
    assert store.claim() is None
    with pytest.raises(ValueError, match="Keep going"):                       # the old Resume says what to tap, in plain words
        store.action({"action": "resume", "id": identity})

    store.action({"action": "keep_going", "id": identity})
    after = store.get(identity)
    assert after["state"] == "queued" and not after["needs_more"]
    assert after["spec"]["max_requests"] == 30 + MORE_REQUESTS and after["spec"]["max_cycles"] == 3 + MORE_CYCLES
    assert after["spec"]["max_token_estimate"] == max(1_000_000, 800_000) + MORE_BYTES
    assert store.claim()                                                       # it works again
    store.action({"action": "keep_going", "id": identity})                     # a second tap changes nothing
    assert store.get(identity)["spec"]["max_requests"] == 30 + MORE_REQUESTS


def test_the_task_board_flag_follows_the_reason_it_stopped(tmp_path):
    store = GoalStore(tmp_path / "goals.sqlite")
    identity = create(store, tmp_path)
    goal = store.claim()
    store.finish(goal, notes(), "paused", "Paused by user")
    mine = store.get(identity)
    assert mine["state"] == "paused" and not mine["needs_more"]               # an ordinary pause is an ordinary Resume
    store.action({"action": "resume", "id": identity})
    assert store.get(identity)["state"] == "queued"
    store.action({"action": "keep_going", "id": identity})                     # plenty of room left: it only resumes
    assert store.get(identity)["spec"]["max_requests"] == 30


def test_at_the_ceiling_keep_going_starts_a_new_run_from_what_was_saved(tmp_path):
    store = GoalStore(tmp_path / "goals.sqlite")
    identity = create(store, tmp_path, max_token_estimate=CEILING_BYTES)
    goal = store.claim()
    store.reserve(goal, CEILING_BYTES - 100_000)
    store.finish(goal, notes(notes=True), "queued", "x", allowance=True)
    store.action({"action": "keep_going", "id": identity})
    after = store.get(identity)
    assert after["state"] == "queued" and after["session_id"] is None and after["checkpoint"]["notes"]
    assert (after["requests"], after["cycles"], after["token_estimate"]) == (0, 0, 0)
    assert after["spec"]["max_requests"] == MORE_REQUESTS and after["spec"]["max_token_estimate"] == MORE_BYTES
    assert store.claim()                                                       # it works again


def _session(log, thread_reads):
    class Fixture:
        def __init__(self, adapter, goal, store):
            self.adapter, self.goal = adapter, goal
        def send(self, _message): pass
        def rpc(self, method, params=None):
            log.append((method, params))
            if method == "turn/start" and "outputSchema" not in params:
                while True:                                              # the model working step by step
                    wrote = self.adapter.checkpoint_required("t")
                    self.adapter.client.stream("POST", "http://127.0.0.1:9/", json={"messages": [{"role": "user", "content": "x" * 150_000}], "max_tokens": 10})
                    if wrote:
                        break
            return {"initialize": {}, "thread/start": {"thread": {"id": "t"}}, "thread/resume": {"thread": {"id": "t", "turns": []}},
                    "turn/start": {"turn": {"id": "turn"}}, "thread/read": {"thread": {"turns": [thread_reads()]}}}[method]
        def wait_turn(self, _identity): return {"status": "completed"}
        def close(self): pass
    return Fixture


class Guard:
    def __init__(self, _client): pass
    def stream(self, *_args, **_kwargs): return self
    def close(self): pass


def test_a_round_that_runs_low_writes_up_pauses_and_the_next_round_starts_from_the_notes(tmp_path):
    store = GoalStore(tmp_path / "goals.sqlite")
    identity = create(store, tmp_path, max_token_estimate=1_000_000)
    log = []
    answer = lambda: {"id": "turn", "items": [{"type": "agentMessage", "text": json.dumps(notes())}]}
    endpoint = ChatEndpoint("http://127.0.0.1:9/v1", "synthetic", "")
    first = execute_cycle(store, store.claim(), endpoint=endpoint, session_factory=_session(log, answer), provider_guard=Guard)
    assert first["state"] == "paused" and first["needs_more"] and first["checkpoint"]["notes"] is True
    assert first["checkpoint"]["evidence"] == ["https://example.test/listing"]
    assert first["token_estimate"] < 1_000_000                                 # it stopped BEFORE the cap, with room to write
    store.action({"action": "keep_going", "id": identity})
    log.clear()
    execute_cycle(store, store.claim(), endpoint=endpoint, session_factory=_session(log, answer), provider_guard=Guard)
    methods = [method for method, _ in log]
    assert "thread/start" in methods and "thread/resume" not in methods        # fresh and light: not the whole earlier conversation
    prompt = json.loads(next(params for method, params in log if method == "turn/start")["input"][0]["text"])
    assert "Do not open the pages listed in evidence" in prompt["task"]["start_here"]
    assert prompt["task"]["saved_checkpoint"]["summary"].startswith("Hall A")


def test_a_round_that_answers_before_the_allowance_is_not_paused(tmp_path):
    store = GoalStore(tmp_path / "goals.sqlite")
    create(store, tmp_path)
    done = lambda: {"id": "turn", "items": [{"type": "agentMessage", "text": json.dumps(notes(decision="ready_for_review"))}]}
    class Quick(_session([], done)):
        def rpc(self, method, params=None):
            return {"initialize": {}, "thread/start": {"thread": {"id": "t"}}, "turn/start": {"turn": {"id": "turn"}},
                    "thread/read": {"thread": {"turns": [done()]}}}[method]
    result = execute_cycle(store, store.claim(), endpoint=ChatEndpoint("http://127.0.0.1:9/v1", "synthetic", ""), session_factory=Quick)
    assert result["state"] == "ready_for_review" and not result["needs_more"] and "notes" not in result["checkpoint"]


def test_a_round_that_stopped_without_a_write_up_still_records_which_pages_it_read(tmp_path):
    from types import SimpleNamespace
    from smara.native_goal_runtime import partial_checkpoint
    store = GoalStore(tmp_path / "goals.sqlite")
    create(store, tmp_path)
    goal = store.claim()
    read = {"id": "a", "type": "mcpToolCall", "tool": "fetch_url", "status": "completed", "arguments": {"url": "https://example.test/listing"}}
    other = {"id": "b", "type": "mcpToolCall", "tool": "source_page", "status": "completed", "arguments": {"source_id": "x", "offset": 8000}}
    saved = partial_checkpoint(SimpleNamespace(observed_items={"a": read, "b": other}, observed_prior_transcript={"turns": []}), goal, 1)
    assert saved["completed_steps"] == ["Observed mcpToolCall fetch_url https://example.test/listing · completed", "Observed mcpToolCall · completed"]
