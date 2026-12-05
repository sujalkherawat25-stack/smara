"""The desktop release check catches what would reach installed apps broken: a signature that does not verify (the app
refuses the update) and a tampered installer. Keys and files here are made up on the spot."""
import base64
import hashlib
import importlib.util
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

SPEC = importlib.util.spec_from_file_location("check_desktop_release", Path(__file__).resolve().parents[1] / "scripts" / "check_desktop_release.py")
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)


def minisign(installer: Path, key: Ed25519PrivateKey, key_id: bytes = b"12345678") -> str:
    """The public key as tauri.conf.json carries it, and the .sig next to the installer, in the format Tauri writes."""
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    pub_text = "untrusted comment: test key\n" + base64.b64encode(b"Ed" + key_id + raw).decode() + "\n"
    digest = hashlib.blake2b(installer.read_bytes(), digest_size=64).digest()
    signature = key.sign(digest)
    trusted = b"timestamp:0\tfile:test.exe"
    sig_text = ("untrusted comment: signature\n" + base64.b64encode(b"ED" + key_id + signature).decode() + "\n"
                + "trusted comment: " + trusted.decode() + "\n" + base64.b64encode(key.sign(signature + trusted)).decode() + "\n")
    Path(f"{installer}.sig").write_text(base64.b64encode(sig_text.encode()).decode(), encoding="utf-8")
    return base64.b64encode(pub_text.encode()).decode()


def test_a_correctly_signed_installer_verifies(tmp_path):
    exe = tmp_path / "Smara Desktop_9.9.9_x64-setup.exe"
    exe.write_bytes(b"installer bytes" * 1000)
    assert check.verify_signature(exe, minisign(exe, Ed25519PrivateKey.generate())) == ""


def test_a_changed_installer_does_not(tmp_path):
    exe = tmp_path / "Smara Desktop_9.9.9_x64-setup.exe"
    exe.write_bytes(b"installer bytes" * 1000)
    pub = minisign(exe, Ed25519PrivateKey.generate())
    exe.write_bytes(b"installer bytes" * 1000 + b"!")
    assert "does not verify" in check.verify_signature(exe, pub)


def test_a_signature_from_another_key_is_named(tmp_path):
    exe = tmp_path / "a.exe"
    exe.write_bytes(b"x")
    pub = minisign(exe, Ed25519PrivateKey.generate(), key_id=b"AAAAAAAA")
    minisign(exe, Ed25519PrivateKey.generate(), key_id=b"BBBBBBBB")
    assert check.verify_signature(exe, pub) == "signed with a different key"


def test_the_version_files_of_this_checkout_agree():
    assert len(set(check.versions().values())) == 1, check.versions()


def test_the_browser_engine_copies_in_the_repository_are_one_file():
    present = [p for p in check.ENGINE_COPIES[:3] if p.exists()]
    assert len(present) == 3 and len({p.read_bytes() for p in present}) == 1
