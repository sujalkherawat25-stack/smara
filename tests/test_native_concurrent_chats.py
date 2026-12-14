"""Two chats at once, against the real engine: both run, neither waits for the other, nothing crosses over.

The window lets the owner open a second chat while the first is still working. That is only honest if the engine
really runs both turns side by side and keeps each chat's messages and requests apart. This drives the real engine
with a model that answers "slow" and "fast" jobs at different speeds.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tests.scripted_engine import Engine, runnable

pytestmark = pytest.mark.skipif(not runnable(), reason="needs the built native engine")


class TwoSpeedModel:
    """Answers by what the owner wrote in the last user message: SLOW waits a few seconds, FAST answers at once."""

    def __init__(self, slow_seconds: float):
        self.slow = slow_seconds
        self.seen: list[str] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                texts = []
                for message in payload.get("messages", []):
                    if message.get("role") == "user":
                        content = message.get("content")
                        texts.append(content if isinstance(content, str) else json.dumps(content))
                last = texts[-1] if texts else ""
                owner.seen.append(last)
                if "SLOW" in last:
                    time.sleep(owner.slow)
                    answer = "answer for the slow chat"
                else:
                    answer = "answer for the fast chat"
                body = ("data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": answer}, "finish_reason": "stop"}]}) + "\n\ndata: [DONE]\n\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _start_turn(engine: Engine, thread: str, text: str):
    engine.request("turn/start", {"threadId": thread, "input": [{"type": "text", "text": text, "text_elements": []}], **engine.turn_extra})


def _watch(engine: Engine):
    """Records every turn end and answer the engine sends, also those that arrive while a request is waiting for its reply."""
    engine.finished = {}
    engine.said = {}
    original = engine._observe

    def observe(message):
        params = message.get("params") or {}
        thread = params.get("threadId")
        if message.get("method") == "item/completed" and (params.get("item") or {}).get("type") == "agentMessage":
            engine.said[thread] = params["item"].get("text") or ""
        if message.get("method") == "turn/completed":
            engine.finished[thread] = (time.monotonic(), engine.said.get(thread, ""))
        original(message)

    engine._observe = observe


def _collect(engine: Engine, wanted: set[str], timeout: float = 120):
    """Waits until every wanted chat has completed a turn. Returns {thread: (finished_at, text)}."""
    deadline = time.monotonic() + timeout
    while not wanted <= set(engine.finished) and time.monotonic() < deadline:
        try:
            message = engine.messages.get(timeout=.2)
        except Exception:
            continue
        if message.get("transport_exited"):
            raise RuntimeError("engine exited: " + "".join(engine.errors)[-1500:])
        engine._observe(message)
    assert wanted <= set(engine.finished), f"these chats never finished: {wanted - set(engine.finished)}"
    return {thread: engine.finished[thread] for thread in wanted}


def test_a_second_chat_runs_while_the_first_is_still_working(tmp_path):
    model = TwoSpeedModel(slow_seconds=6)
    try:
        with Engine(tmp_path, model) as engine:
            _watch(engine)
            slow = engine.thread
            fast = engine.request("thread/start", {"cwd": str(engine.workspace), "approvalPolicy": "on-request"})["thread"]["id"]
            assert fast != slow
            started = time.monotonic()
            _start_turn(engine, slow, "SLOW job please")
            time.sleep(1)                                           # the owner opens another chat and writes there
            _start_turn(engine, fast, "FAST job please")
            done = _collect(engine, {slow, fast})
            assert set(done) == {slow, fast}
            fast_at, fast_text = done[fast][0] - started, done[fast][1]
            slow_at, slow_text = done[slow][0] - started, done[slow][1]
            assert fast_at < slow_at, "the quick chat must not wait for the slow one"
            assert fast_at < 5.5, f"the quick chat took {fast_at:.1f}s although the slow one needs 6s"
            assert "fast" in fast_text and "slow" not in fast_text, "answers must not cross over"
            assert "slow" in slow_text and "fast" not in slow_text
    finally:
        model.close()


def test_coming_back_to_a_working_chat_resumes_it_without_stopping_it(tmp_path):
    """The window reopens a chat with thread/resume. For a chat that is mid-turn this must show the running turn and let it finish."""
    model = TwoSpeedModel(slow_seconds=6)
    try:
        with Engine(tmp_path, model) as engine:
            _watch(engine)
            slow = engine.thread
            _start_turn(engine, slow, "SLOW job please")
            time.sleep(1)
            other = engine.request("thread/start", {"cwd": str(engine.workspace), "approvalPolicy": "on-request"})["thread"]["id"]
            _start_turn(engine, other, "FAST job please")        # the owner went away and started something else
            time.sleep(1)
            back = engine.request("thread/resume", {"threadId": slow, "modelProvider": "smara_chat_adapter", "approvalPolicy": "on-request"})
            statuses = [turn.get("status") for turn in back["thread"].get("turns", [])]
            assert "inProgress" in statuses, f"the window needs to see the turn is still running, got {statuses}"
            done = _collect(engine, {slow, other})
            assert "slow" in done[slow][1] and "fast" in done[other][1], "both finished with their own answers"
    finally:
        model.close()


def test_the_open_chat_is_still_listed_and_readable_while_another_works(tmp_path):
    """What the window does when the owner comes back: read the working chat from the engine (thread/read)."""
    model = TwoSpeedModel(slow_seconds=5)
    try:
        with Engine(tmp_path, model) as engine:
            _watch(engine)
            slow = engine.thread
            _start_turn(engine, slow, "SLOW job please")
            time.sleep(1)
            fast = engine.request("thread/start", {"cwd": str(engine.workspace), "approvalPolicy": "on-request"})["thread"]["id"]
            listing = engine.request("thread/list", {"limit": 50, "cwd": str(engine.workspace), "archived": False})
            ids = {item["id"] for item in listing["data"]}
            assert slow in ids or fast in ids
            read = engine.request("thread/read", {"threadId": slow, "includeTurns": True})
            statuses = [turn.get("status") for turn in read["thread"].get("turns", [])]
            assert "inProgress" in statuses, f"the working chat should read as in progress, got {statuses}"
            done = _collect(engine, {slow})
            assert "slow" in done[slow][1]
    finally:
        model.close()
