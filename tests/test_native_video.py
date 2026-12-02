"""Smara's video maker: MP4 packing, project-folder safety, voice lines, Kavya and her built-in skills, and one real render."""
import base64
import io
import json
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from smara import native_skills as skills
from smara import native_video as nv
from smara import video_mp4 as mp4
from smara.native_agents import PRESETS, clean_agent


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state" / "desktop.json"))
    monkeypatch.setenv("SMARA_AGENT_SKILLS_DIR", str(tmp_path / "skills"))
    project = tmp_path / "project"
    project.mkdir()
    return str(project)


def _wav(seconds=0.5, rate=48000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(rate)
        clip.writeframes(b"\x00\x00" * int(seconds * rate))
    return out.getvalue()


# ------------------------------------------------------------------------------------------------ MP4 packing
def _find(data, path, start=0, end=None):
    """Body (start, end) of the first box along a path like [b'moov', b'trak']."""
    for kind, body, stop in mp4.boxes(data, start, end):
        if kind == path[0]:
            return (body, stop) if len(path) == 1 else _find(data, path[1:], body, stop)
    return None


def test_the_mp4_index_comes_first_and_points_at_each_sample(tmp_path):
    video = mp4.Track("video", 90000, b"\x01\x64\x00\x28\xff\xe1\x00\x00\x01\x00\x00", width=1080, height=1920)
    frames = [bytes([i]) * (100 + i) for i in range(6)]
    for i, frame in enumerate(frames):
        video.add(frame, 3000, keyframe=(i == 0))
    audio = mp4.Track("audio", 48000, bytes([0x11, 0x90]))
    sounds = [bytes([200 + i]) * 50 for i in range(9)]
    for sound in sounds:
        audio.add(sound, 1024)
    path = tmp_path / "x.mp4"
    size = mp4.write(path, [video, audio])
    data = path.read_bytes()
    assert size == len(data)
    assert [b[0] for b in mp4.boxes(data)] == [b"ftyp", b"moov", b"mdat"]          # plays before it has fully downloaded
    traks = [b for b in mp4.boxes(data, *_find(data, [b"moov"])) if b[0] == b"trak"]
    assert len(traks) == 2
    for (kind, body, stop), samples in zip(traks, (frames, sounds)):
        stco = _find(data, [b"mdia", b"minf", b"stbl", b"stco"], body, stop)
        count = struct.unpack(">I", data[stco[0] + 4:stco[0] + 8])[0]
        offsets = struct.unpack(f">{count}I", data[stco[0] + 8:stco[0] + 8 + 4 * count])
        assert [data[o:o + len(s)] for o, s in zip(offsets, samples)] == samples
    stss = _find(data, [b"mdia", b"minf", b"stbl", b"stss"], traks[0][1], traks[0][2])
    assert struct.unpack(">II", data[stss[0] + 4:stss[0] + 12]) == (1, 1)            # only the first frame is a keyframe
    mvhd = _find(data, [b"moov", b"mvhd"])
    assert struct.unpack(">II", data[mvhd[0] + 12:mvhd[0] + 20]) == (1000, 200)       # 6 frames at 30 fps = 0.2 s


def test_a_mp4_needs_video_first():
    with pytest.raises(ValueError):
        mp4.write("unused.mp4", [mp4.Track("audio", 48000, b"\x11\x90", samples=[(b"x", 1024, 0, True)])])


# ------------------------------------------------------------------------------------------------ safety and plans
def test_files_stay_inside_the_project(ws):
    for bad in ("../x.html", "C:/Windows/win.ini", ".smara/x.html"):
        with pytest.raises(ValueError):
            nv.call("video_render", {"composition": bad, "path": "v.mp4", "duration": 1}, ws)
    with pytest.raises(ValueError, match="html"):
        (Path(ws) / "notes.txt").write_text("x")
        nv.call("video_render", {"composition": "notes.txt", "path": "v.mp4", "duration": 1}, ws)
    with pytest.raises(ValueError, match="Unexpected"):
        nv.call("video_render", {"composition": "a.html", "path": "v.mp4", "duration": 1, "upload": True}, ws)


def test_the_sound_plan_is_checked_before_anything_runs(ws):
    root = Path(ws)
    (root / "v.wav").write_bytes(_wav())
    plan = nv._audio_plan(root, [{"file": "v.wav", "start": 1}, {"music": "nostalgic", "volume": 0.7}, {"sfx": "chime", "start": 2},
                                 {"silence": 3, "end": 4}])
    assert [t["kind"] for t in plan] == ["file", "music", "sfx", "silence"] and plan[0]["role"] == "voice"
    for bad, reason in (([{"sfx": "explosion"}], "sfx is one of"), ([{"music": "rock"}], "music is one of"),
                        ([{"file": "v.wav", "volume": 5}], "volume"), ([{"file": "../v.wav"}], "inside"), ([{"nothing": 1}], "give file")):
        with pytest.raises(ValueError, match=reason):
            nv._audio_plan(root, bad)


def test_voice_lines_go_to_sarvam_once_and_are_reused(ws, monkeypatch):
    sent = []
    monkeypatch.setattr(nv, "_sarvam_ready", lambda: True)
    monkeypatch.setattr(nv, "_sarvam_line", lambda line, http=None: sent.append(line) or _wav(1.25))
    lines = [{"id": "s01-l1", "text": "पापा… आप आओगे ना?", "voice": "chhavi_hi_kids", "pace": 1.0}, {"id": "s01-l2", "text": "Bas paanch minute."}]
    first = nv.call("video_voice", {"lines": lines}, ws)
    assert [l["seconds"] for l in first["lines"]] == [1.25, 1.25] and first["spoken_seconds"] == 2.5
    assert sent[0]["language"] == "hi-IN" and sent[1]["language"] == "en-IN" and sent[1]["voice"] == "roopa_hi_companion"
    assert all((Path(ws) / l["file"]).is_file() for l in first["lines"])
    again = nv.call("video_voice", {"lines": lines}, ws)
    assert again["reused"] == 2 and len(sent) == 2                       # nothing sent or billed twice
    with pytest.raises(ValueError, match="1-300"):
        nv.call("video_voice", {"lines": [{"text": "x" * 301}]}, ws)


def test_a_sarvam_request_uses_the_named_voice_model(monkeypatch):
    import smara.native_voice as voice
    bodies = []
    monkeypatch.setattr(voice, "request", lambda http, path, **kw: bodies.append(kw["json"]) or {"audios": [base64.b64encode(_wav()).decode()]})
    nv._sarvam_line({"id": "a", "text": "नमस्ते", "language": "hi-IN", "voice": "simran_hi_latenight", "pace": 0.9, "temperature": 0.7, "pitch": 0.2}, http=object())
    nv._sarvam_line({"id": "b", "text": "Hi", "language": "en-IN", "voice": "anand", "pace": 1, "temperature": 0.6, "pitch": 0.2}, http=object())
    assert bodies[0]["model"] == "bulbul:v4-flash" and "pitch" not in bodies[0] and bodies[0]["speech_sample_rate"] == 48000
    assert bodies[1]["model"] == "bulbul:v3" and bodies[1]["pitch"] == 0.2


def test_without_sarvam_a_missing_windows_voice_says_what_to_do(ws, monkeypatch):
    monkeypatch.setattr(nv, "_sarvam_ready", lambda: False)
    monkeypatch.setattr(nv, "_windows_voices", lambda: ["Microsoft Zira Desktop|en-US"])
    monkeypatch.setattr(nv.os, "name", "nt")
    with pytest.raises(ValueError, match="Sarvam key"):
        nv.call("video_voice", {"lines": [{"text": "नमस्ते"}]}, ws)


def test_only_voice_lines_ask_first():
    names = {t["name"] for t in nv.TOOLS}
    assert names == {"video_new", "video_voices", "video_voice", "video_stills", "video_render"}
    assert [n for n in sorted(names) if nv.approval_mode(n) == "prompt"] == ["video_voice"]
    source = Path(nv.__file__).with_name("native_runtime.py").read_text(encoding="utf-8")
    assert '"mcp_servers.smara_video.enabled": True' in source and 'video_approval(entry["name"])' in source


def test_a_new_composition_never_overwrites(ws):
    first = nv.call("video_new", {"path": "video/reel", "title": "<b>Diwali</b>"}, ws)
    second = nv.call("video_new", {"path": "video/reel.html"}, ws)
    assert first["path"] == "video/reel.html" and second["path"] == "video/reel (2).html"
    page = (Path(ws) / first["path"]).read_text(encoding="utf-8")
    assert "data-from" in page and "<b>" not in page and "1080px" in page


# ------------------------------------------------------------------------------------------------ Kavya
def test_kavya_is_a_built_in_employee():
    kavya = next(p for p in PRESETS if p["id"] == "kavya")
    assert clean_agent(kavya)["role"] == "Videos" and "Never post" in kavya["instructions"]


def test_kavyas_built_in_skills_are_valid_and_cannot_be_forgotten(ws):
    built = skills.all_for("kavya")
    assert {s["name"] for s in built} == {"Story reel", "Product or offer reel", "Explainer or how-to video", "Change a video after feedback"}
    for skill in built:
        skills.clean({**skill, "when_to_use": skill["when"]})          # within every limit, and holds no secrets
        assert all(tool in " ".join(skill["steps"]) for tool in ("video_",))
    assert "Story reel" in skills.brief("kavya") and skills.all_for("kiran") == []
    with pytest.raises(ValueError, match="built in"):
        skills.forget("kavya", "Story reel")
    skills.record_use("kavya", skills.find("kavya", "Story reel"))
    assert not (Path(skills.root()) / "kavya").exists()                    # using a built-in skill writes nothing
    mine = skills.save("kavya", {"name": "Story reel", "when_to_use": "Owner's way", "steps": ["Do it my way"]})
    assert skills.find("kavya", "Story reel")["steps"] == ["Do it my way"] and mine["version"] == 2
    skills.forget("kavya", "Story reel")
    assert skills.find("kavya", "Story reel").get("built_in") is True    # the built-in steps come back


# ------------------------------------------------------------------------------------------------ one real render
def test_a_real_reel_renders_in_the_pcs_browser(ws):
    from smara.smara_bridge import find_browser
    if not find_browser("auto"):
        pytest.skip("no Edge or Chrome on this machine")
    root = Path(ws)
    (root / "video").mkdir()
    (root / "video" / "line.wav").write_bytes(_wav(0.6))
    (root / "video" / "r.html").write_text(
        "<html><body style='margin:0;background:#000'>"
        "<div data-from='0' data-to='0.5' style='position:absolute;inset:0;background:rgb(255,0,0)'></div>"
        "<div data-from='0.5' data-to='1' style='position:absolute;inset:0;background:rgb(0,0,255)'></div>"
        "<img src='https://example.com/x.png'></body></html>", encoding="utf-8")
    sheet = nv.call("video_stills", {"composition": "video/r.html", "times": [0.2, 0.7], "width": 240, "height": 426}, ws)
    assert sheet["_image"] and (root / sheet["sheet"]).is_file()
    from PIL import Image
    picture = Image.open(root / sheet["sheet"]).convert("RGB")
    assert picture.getpixel((60, 60))[0] > 200 and picture.getpixel((8 + 300 + 8 + 60, 60))[2] > 200     # red, then blue
    out = nv.call("video_render", {"composition": "video/r.html", "path": "video/r.mp4", "duration": 1, "width": 240, "height": 426,
                                   "audio": [{"file": "video/line.wav", "start": 0.1}, {"music": "warm"}, {"sfx": "chime", "start": 0.3}]}, ws)
    assert out["frames"] == 30 and out["sound"]["loudness_lufs"] is not None
    data = (root / "video" / "r.mp4").read_bytes()
    assert [b[0] for b in mp4.boxes(data)] == [b"ftyp", b"moov", b"mdat"]
    again = nv.call("video_render", {"composition": "video/r.html", "path": "video/r.mp4", "duration": 0.5, "width": 240, "height": 426}, ws)
    assert again["path"] == "video/r (2).mp4"                                # never over an earlier version
    if shutil.which("ffprobe"):
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,nb_frames", "-of", "json",
                                str(root / "video" / "r.mp4")], capture_output=True, text=True, check=True)
        streams = json.loads(probe.stdout)["streams"]
        assert {s["codec_name"] for s in streams} == {"h264", "aac"} and streams[0]["width"] == 240
