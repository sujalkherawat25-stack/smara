import base64
import io
import json
import wave
import httpx
import pytest
from smara.native_voice import operate, VoiceError


def wav(seconds=1):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(8000); audio.writeframes(b"\0\0" * 8000 * seconds)
    return base64.b64encode(stream.getvalue()).decode()


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setattr("smara.native_voice.voice_key", lambda: "synthetic-not-a-secret")


def test_contract_roundtrip_offline(key):
    calls = []
    def transport(request):
        calls.append(request)
        assert request.headers["api-subscription-key"] == "synthetic-not-a-secret"
        if request.url.path == "/text-to-speech":
            value = json.loads(request.content)
            assert value["model"] == "bulbul:v3" and value["language_code"] == "en-IN"
            assert "pitch" not in value and "enable_preprocessing" not in value
            return httpx.Response(200, json={"audios": [wav()]})
        assert request.url.path == "/speech-to-text"
        assert b"saaras:v3" in request.content and b"filename=\"recording.wav\"" in request.content
        return httpx.Response(200, json={"transcript": "Synthetic speech", "language_code": "en-IN"})
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        audio = operate({"action": "synthesize", "text": "Synthetic speech"}, http=client)
        result = operate({"action": "transcribe", "audio": audio["audio"], "mime": "audio/wav", "language": "unknown"}, http=client)
    assert result["transcript"] == "Synthetic speech" and len(calls) == 2


@pytest.mark.parametrize("value", [{"action": "synthesize", "text": "x" * 2501}, {"action": "transcribe", "audio": "bad", "mime": "audio/webm"}, {"action": "transcribe", "audio": wav(31), "mime": "audio/wav"}, {"action": "synthesize", "text": "hi", "language": "unsupported"}])
def test_invalid_inputs_never_upload(key, value):
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("Unexpected upload"))) as client:
        with pytest.raises(VoiceError):
            operate(value, http=client)


def test_provider_error_is_redacted_and_not_retried(key):
    calls = []
    def transport(request):
        calls.append(request)
        return httpx.Response(401, text="private provider body synthetic-not-a-secret")
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        with pytest.raises(VoiceError, match="HTTP 401") as error:
            operate({"action": "synthesize", "text": "Hello"}, http=client)
    assert "private" not in str(error.value) and len(calls) == 1


def test_voice_does_not_inherit_dedicated_ocr_alias(monkeypatch):
    aliases = []
    monkeypatch.setattr("smara.native_documents.sarvam_key", lambda alias: aliases.append(alias) or "synthetic")
    assert operate({"action": "status"})["configured"]
    assert aliases == ["SMARA_VOICE_API_KEY"]


def test_cli_will_not_overwrite_or_upload_before_output_validation(tmp_path, monkeypatch):
    from smara.native_voice import main
    monkeypatch.setattr("smara.native_voice.operate", lambda *_args, **_kwargs: pytest.fail("Unexpected paid request"))
    existing = tmp_path / "existing.wav"
    existing.write_bytes(b"synthetic existing file")
    assert main(["speak", "Synthetic text", "--out", str(existing)]) == 1
    assert main(["speak", "Synthetic text", "--out", str(tmp_path / "missing" / "new.wav")]) == 1
    assert existing.read_bytes() == b"synthetic existing file"


def _no_key(monkeypatch):
    def refuse():
        raise VoiceError("no key")
    monkeypatch.setattr("smara.native_voice.voice_key", refuse)


def test_signed_in_without_a_speech_key_uses_smara_and_never_sarvam(monkeypatch):
    _no_key(monkeypatch)
    monkeypatch.setattr("smara.native_voice.hosted_route", lambda: ("https://smara.test/x", {"Authorization": "Bearer sma_test"}))
    seen = []
    def transport(request):
        seen.append(request)
        assert request.url.host == "smara.test" and request.url.path == "/x/bridge/stt" and request.headers["authorization"] == "Bearer sma_test"
        body = json.loads(request.content)
        assert body["mime"] == "audio/wav" and body["audio"]
        return httpx.Response(200, json={"transcript": "namaste", "language": "unknown"})
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        got = operate({"action": "transcribe", "audio": wav(), "mime": "audio/wav", "language": "unknown"}, http=client)
    assert got["transcript"] == "namaste" and len(seen) == 1
    assert operate({"action": "status"})["configured"] is True


def test_a_saved_key_wins_over_smara(key, monkeypatch):
    monkeypatch.setattr("smara.native_voice.hosted_route", lambda: pytest.fail("the hosted route must not be used"))
    def transport(request):
        assert request.url.host == "api.sarvam.ai"
        return httpx.Response(200, json={"transcript": "own key", "language_code": "en-IN"})
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        assert operate({"action": "transcribe", "audio": wav(), "mime": "audio/wav"}, http=client)["transcript"] == "own key"


def test_no_key_and_not_signed_in_uploads_nothing(monkeypatch):
    _no_key(monkeypatch)
    monkeypatch.setattr("smara.native_voice.hosted_route", lambda: None)
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("Unexpected upload"))) as client:
        with pytest.raises(VoiceError, match="Sign in to Smara"):
            operate({"action": "transcribe", "audio": wav(), "mime": "audio/wav"}, http=client)
    assert operate({"action": "status"})["configured"] is False


@pytest.mark.parametrize("status,body,expect", [(401, {}, "Sign in again"), (429, {"error": {"message": "Please try again tomorrow."}}, "tomorrow"),
                                                 (502, {"error": {"message": "private provider text"}}, "did not work"), (200, {"nope": 1}, "no usable transcript")])
def test_smara_voice_failures_are_plain(monkeypatch, status, body, expect):
    _no_key(monkeypatch)
    monkeypatch.setattr("smara.native_voice.hosted_route", lambda: ("https://smara.test", {"Authorization": "Bearer sma_test"}))
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(status, json=body))) as client:
        with pytest.raises(VoiceError, match=expect) as error:
            operate({"action": "transcribe", "audio": wav(), "mime": "audio/wav"}, http=client)
    assert "private" not in str(error.value)


def test_signed_in_without_a_speech_key_hears_replies_through_smara(monkeypatch):
    _no_key(monkeypatch)
    monkeypatch.setattr("smara.native_voice.hosted_route", lambda: ("https://smara.test/x", {"Authorization": "Bearer sma_test"}))
    seen = []
    def transport(request):
        seen.append(request)
        assert request.url.host == "smara.test" and request.url.path == "/x/bridge/tts" and request.headers["authorization"] == "Bearer sma_test"
        assert json.loads(request.content) == {"text": "Ho gaya!", "language": "hi-IN", "voice": "ishita", "format": "wav"}
        return httpx.Response(200, json={"audio": wav(), "mime": "audio/wav"})
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        got = operate({"action": "synthesize", "text": "Ho gaya!", "language": "hi-IN"}, http=client)
    assert got["mime"] == "audio/wav" and base64.b64decode(got["audio"]).startswith(b"RIFF") and len(seen) == 1


@pytest.mark.parametrize("status,body,expect", [(401, {}, "Sign in again"), (429, {"error": {"message": "today's speaking allowance"}}, "allowance"),
                                                 (502, {"error": {"message": "private provider text"}}, "did not work"),
                                                 (200, {"audio": base64.b64encode(b"not audio").decode()}, "no playable audio")])
def test_smara_speech_failures_are_plain(monkeypatch, status, body, expect):
    _no_key(monkeypatch)
    monkeypatch.setattr("smara.native_voice.hosted_route", lambda: ("https://smara.test", {"Authorization": "Bearer sma_test"}))
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(status, json=body))) as client:
        with pytest.raises(VoiceError, match=expect) as error:
            operate({"action": "synthesize", "text": "hello", "language": "en-IN"}, http=client)
    assert "private" not in str(error.value)


def test_speaking_without_a_key_or_sign_in_sends_nothing(monkeypatch):
    _no_key(monkeypatch)
    monkeypatch.setattr("smara.native_voice.hosted_route", lambda: None)
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("Unexpected upload"))) as client:
        with pytest.raises(VoiceError, match="Sign in to Smara"):
            operate({"action": "synthesize", "text": "hello", "language": "en-IN"}, http=client)


def _serve(monkeypatch, transport, lines, idle=5):
    from smara import native_voice
    real = httpx.Client
    made = []
    def client(**options):
        made.append(options)
        return real(transport=httpx.MockTransport(transport), **options)
    monkeypatch.setattr(native_voice.httpx, "Client", client)
    out = io.StringIO()
    assert native_voice.serve(io.StringIO("".join(line + "\n" for line in lines)), out, idle=idle) == 0
    return [json.loads(line) for line in out.getvalue().splitlines()], made


def test_the_kept_voice_helper_answers_in_order_on_one_connection(key, monkeypatch):
    seen = []
    def transport(request):
        seen.append(request.url.path)
        if request.url.path == "/text-to-speech":
            return httpx.Response(200, json={"audios": [wav()]})
        return httpx.Response(200, json={"transcript": "Synthetic speech", "language_code": "en-IN"})
    replies, made = _serve(monkeypatch, transport, [
        json.dumps({"action": "synthesize", "text": "Synthetic speech"}),
        "",
        json.dumps({"action": "transcribe", "audio": wav(), "mime": "audio/wav", "language": "unknown"}),
        json.dumps({"action": "status"}),
    ])
    assert [list(reply) for reply in replies] == [["result"], ["result"], ["result"]]
    assert replies[0]["result"]["mime"] == "audio/wav" and replies[1]["result"]["transcript"] == "Synthetic speech"
    assert [path for path in seen if path != "/"] == ["/text-to-speech", "/speech-to-text"] and len(made) == 1


def test_the_kept_helper_opens_its_connection_once_before_the_first_clip(key, monkeypatch):
    from smara import native_voice
    seen = []
    client = httpx.Client(transport=httpx.MockTransport(lambda request: seen.append((request.method, str(request.url))) or httpx.Response(404)))
    first = native_voice.warm(client)
    first.join(5)
    assert native_voice.warm(client) is None                 # once per helper
    assert seen == [("GET", native_voice.API)]                # a plain look at the address, nothing of the owner's
    # Signed in with no key of their own: the connection to Smara's server is the one opened.
    monkeypatch.setattr(native_voice, "has_own_key", lambda: False)
    monkeypatch.setattr(native_voice, "hosted_route", lambda: ("https://smara.example", {"Authorization": "Bearer t"}))
    client = httpx.Client(transport=httpx.MockTransport(lambda request: seen.append((request.method, str(request.url))) or httpx.Response(200)))
    native_voice.warm(client).join(5)
    assert seen[-1] == ("GET", "https://smara.example/health")
    # Neither: nothing is opened.
    monkeypatch.setattr(native_voice, "hosted_route", lambda: None)
    assert native_voice.warm(httpx.Client()) is None
    # A failing look never reaches the owner: the status still answers.
    def broken(request):
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(native_voice, "hosted_route", lambda: ("https://smara.example", {}))
    client = httpx.Client(transport=httpx.MockTransport(broken))
    assert native_voice.operate({"action": "status"}, http=client)["configured"] is True


def test_a_bad_request_gets_a_plain_error_and_the_helper_keeps_going(key, monkeypatch):
    def transport(request):
        if request.url.path == "/text-to-speech":
            return httpx.Response(500, text="provider stack trace with secrets")
        return httpx.Response(200, json={"transcript": "ok", "language_code": "en-IN"})
    replies, _ = _serve(monkeypatch, transport, [
        "{not json",
        json.dumps({"action": "record_everything"}),
        json.dumps({"action": "synthesize", "text": "x"}),
        json.dumps({"action": "transcribe", "audio": wav(), "mime": "audio/wav", "language": "unknown"}),
    ])
    assert "error" in replies[0] and replies[1] == {"error": "Unsupported voice action"}
    assert "HTTP 500" in replies[2]["error"] and "secrets" not in replies[2]["error"]
    assert replies[3]["result"]["transcript"] == "ok"


def test_an_unexpected_failure_is_plain_and_does_not_end_the_helper(key, monkeypatch):
    from smara import native_voice
    calls = []
    def boom(value, *, http=None):
        calls.append(value)
        if len(calls) == 1:
            raise KeyError("C:\\Users\\someone\\secret path")
        return {"ok": True}
    monkeypatch.setattr(native_voice, "operate", boom)
    replies, _ = _serve(monkeypatch, lambda request: httpx.Response(200), ['{"action": "status"}', '{"action": "status"}'])
    assert replies == [{"error": "Voice is unavailable on this PC right now. Try again."}, {"result": {"ok": True}}]


def test_the_kept_voice_helper_ends_when_idle(monkeypatch):
    import os
    import time
    from smara import native_voice
    read, write = os.pipe()
    stdin = os.fdopen(read, "r", closefd=False)     # never closed while the helper's reader thread may be waiting on it
    started = time.monotonic()
    assert native_voice.serve(stdin, io.StringIO(), idle=0.2) == 0
    assert time.monotonic() - started < 5
    os.close(write)                                 # the reader thread now sees the end and stops
    time.sleep(0.2)
    os.close(read)


def test_the_packaged_engine_routes_the_voice_helper():
    from pathlib import Path
    entry = (Path(__file__).resolve().parents[1] / "scripts" / "native_cli_entry.py").read_text(encoding="utf-8")
    assert '["--native-voice"]' in entry
    import inspect
    from smara import native_management
    assert '["--native-voice"]' in inspect.getsource(native_management.main)


def test_an_employees_voice_and_mp3_reach_the_speech_service_and_an_older_server_still_plays(monkeypatch):
    # 29 Dec 2026: each employee speaks in their own voice; MP3 is a third of WAV's size, so a sentence arrives sooner.
    _no_key(monkeypatch)
    monkeypatch.setattr("smara.native_voice.hosted_route", lambda: ("https://smara.test", {"Authorization": "Bearer sma_test"}))
    mp3 = base64.b64encode(b"ID3" + b"\0" * 64).decode()
    asked = []
    def new_server(request):
        asked.append(json.loads(request.content))
        return httpx.Response(200, json={"audio": mp3, "mime": "audio/mpeg"})
    with httpx.Client(transport=httpx.MockTransport(new_server)) as client:
        got = operate({"action": "synthesize", "text": "Ho gaya!", "language": "hi-IN", "voice": "rahul", "format": "mp3"}, http=client)
        operate({"action": "synthesize", "text": "Ho gaya!", "language": "hi-IN", "voice": "rohan", "format": "flac"}, http=client)
    assert got["mime"] == "audio/mpeg"
    assert [(a["voice"], a["format"]) for a in asked] == [("rahul", "mp3"), ("ishita", "wav")]     # unknown voice or format: Smara's WAV
    def old_server(request):                         # before voices: ignores both and answers with WAV and no mime
        return httpx.Response(200, json={"audio": wav()})
    with httpx.Client(transport=httpx.MockTransport(old_server)) as client:
        got = operate({"action": "synthesize", "text": "Ho gaya!", "language": "hi-IN", "voice": "rahul", "format": "mp3"}, http=client)
    assert got["mime"] == "audio/wav" and base64.b64decode(got["audio"]).startswith(b"RIFF")
    def wrong_bytes(request):
        return httpx.Response(200, json={"audio": wav(), "mime": "audio/mpeg"})
    with httpx.Client(transport=httpx.MockTransport(wrong_bytes)) as client, pytest.raises(VoiceError, match="no playable audio"):
        operate({"action": "synthesize", "text": "Ho gaya!", "language": "hi-IN", "format": "mp3"}, http=client)
