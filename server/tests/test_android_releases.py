"""Smara for Android outside the Play Store: the page, the current APK, and the update check offer only a whole, matching file."""
import hashlib
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.android_releases import router

APK = b"PK\x03\x04 an android app"
RELEASE = {"version": "0.3.0", "code": 5, "file": "Smara-0.3.0.apk", "sha256": hashlib.sha256(APK).hexdigest(),
           "notes": "Tells you about updates"}


def client(tmp_path, latest=None, apk=APK):
    app = FastAPI()
    app.include_router(router)
    app.state.settings = SimpleNamespace(desktop_releases_dir=str(tmp_path), public_base_url="https://ai.example.com/smara")
    folder = tmp_path / "android"
    folder.mkdir(exist_ok=True)
    if latest:
        (folder / latest["file"]).write_bytes(apk)
        (folder / "latest.json").write_text(json.dumps(latest))
    return TestClient(app)


def test_the_app_learns_of_the_current_release(tmp_path):
    got = client(tmp_path, RELEASE).get("/android/latest", headers={"User-Agent": "Smara-Android/0.2.1"})
    assert got.status_code == 200
    assert got.json() == {"version": "0.3.0", "code": 5, "notes": "Tells you about updates", "page": "https://ai.example.com/smara/android",
                          "url": "https://ai.example.com/smara/android/smara.apk", "sha256": RELEASE["sha256"]}


def test_the_download_is_the_current_apk(tmp_path):
    got = client(tmp_path, RELEASE).get("/android/smara.apk")
    assert got.status_code == 200 and got.content == APK
    assert got.headers["content-type"] == "application/vnd.android.package-archive"
    assert "Smara-0.3.0.apk" in got.headers["content-disposition"]


def test_the_page_names_the_version_link_and_fingerprint(tmp_path):
    got = client(tmp_path, RELEASE).get("/android")
    assert got.status_code == 200
    assert 'href="android/smara.apk"' in got.text and "Smara 0.3.0" in got.text
    assert RELEASE["sha256"] in got.text and "waitlist" in got.text


def test_nothing_is_offered_without_a_whole_release(tmp_path):
    c = client(tmp_path)
    assert c.get("/android/latest").status_code == 204
    assert c.get("/android/smara.apk").status_code == 404
    assert "not out yet" in c.get("/android").text
    for broken in ({**RELEASE, "file": "../../etc/passwd"}, {**RELEASE, "code": "5"}, {**RELEASE, "sha256": "abc"},
                   {**RELEASE, "version": "latest"}):
        (tmp_path / "android" / "latest.json").write_text(json.dumps(broken))
        assert c.get("/android/latest").status_code == 204
    (tmp_path / "android" / "latest.json").write_text(json.dumps({**RELEASE, "file": "Smara-9.9.9.apk"}))    # the APK is not there
    assert c.get("/android/latest").status_code == 204


def test_a_file_that_does_not_match_its_fingerprint_is_not_offered(tmp_path):
    c = client(tmp_path, RELEASE, apk=b"something else")
    assert c.get("/android/latest").status_code == 204
    assert c.get("/android/smara.apk").status_code == 404
    assert "not out yet" in c.get("/android").text
