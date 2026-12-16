import json

from smara.native_runtime import ConnectorReload

TURN = {"id": 3, "method": "turn/start", "params": {}}


def test_a_new_sign_in_reconnects_before_the_next_message_only_once(tmp_path):
    reload = ConnectorReload(tmp_path)
    assert reload.before(TURN) == ""
    (tmp_path / ".credentials.json").write_text("{}")
    assert reload.before({"id": 1, "method": "thread/read"}) == ""
    request = json.loads(reload.before(TURN))
    assert request["method"] == "config/mcpServer/reload"
    assert reload.answers({"id": request["id"], "result": {}})
    assert not reload.answers({"id": 3, "result": {}})
    assert not reload.answers({"id": request["id"], "method": "item/started"})
    assert reload.before(TURN) == ""


def test_a_sign_in_that_was_there_at_start_does_not_reconnect(tmp_path):
    (tmp_path / ".credentials.json").write_text("{}")
    assert ConnectorReload(tmp_path).before(TURN) == ""
