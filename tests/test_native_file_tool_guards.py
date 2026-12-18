"""Smara's own file tools run outside the sandbox: they must not open keys, Smara's own state, or hidden streams.

All data is made up and lives in a temporary pretend user folder; the owner's real folders are never touched.
"""
from pathlib import Path

import pytest

from smara import native_browser_transfer as transfer
from smara import native_docs, native_documents, native_office, native_pdf
from smara import native_secret_paths as secrets


@pytest.fixture()
def pc(tmp_path, monkeypatch):
    """A pretend user folder that is also the open project (the owner picked their home folder)."""
    home = tmp_path / "user"
    for folder in (".ssh", ".aws", "AppData/Roaming/Smara/native-runtime/sessions", "Documents"):
        (home / folder).mkdir(parents=True)
    (home / ".ssh" / "notes.txt").write_text("MADE-UP")
    (home / "AppData/Roaming/Smara/credentials.json").write_text('{"k": "MADE-UP"}')
    (home / "AppData/Roaming/Smara/native-runtime/sessions/chat.json").write_text('{"x": 1}')
    (home / "Documents" / "ok.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    (home / "Documents" / "ok.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    monkeypatch.setattr(secrets.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData/Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData/Local"))
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(home / "AppData/Roaming/Smara/desktop.json"))
    monkeypatch.delenv("SMARA_DESKTOP_CREDENTIALS", raising=False)
    return home


def test_the_guard_names_secret_places_and_files(pc):
    assert secrets.secret_reason(pc / ".ssh" / "notes.txt")
    assert secrets.secret_reason(pc / "AppData/Roaming/Smara/native-runtime/sessions/chat.json")      # Smara's own state, even unlisted ones
    for name in ("credentials.json", ".env", ".env.production", "id_rsa", "id_ed25519.pub", "server.pem", "wallet.kdbx", "bank-logins.dat"):
        assert secrets.secret_reason(pc / "Documents" / name), name
    for name in ("invoice.docx", "environment.xlsx", "keys-to-the-shop.pdf", "credentials.xlsx"):
        assert not secrets.secret_reason(pc / "Documents" / name), name


def test_a_folder_made_after_start_is_still_covered(pc):
    late = pc / ".gnupg"
    late.mkdir()
    assert secrets.secret_reason(late / "pubring.kbx")


def test_doc_read_refuses_keys_state_and_streams(pc):
    for path in (".ssh/notes.txt", "AppData/Roaming/Smara/credentials.json", "AppData/Roaming/Smara/native-runtime/sessions/chat.json"):
        with pytest.raises(native_docs.DocsError):
            native_docs.call("doc_read", {"path": path}, str(pc))
    for path in ("Documents/ok.pdf:evil", "Documents/ok.pdf::$DATA", "C:/Windows/win.ini"):
        with pytest.raises(native_docs.DocsError):
            native_docs.call("doc_read", {"path": path}, str(pc))


def test_doc_make_cannot_hide_bytes_in_a_stream(pc):
    (pc / "Documents" / "plain.txt").write_text("hello")
    with pytest.raises(native_docs.DocsError):
        native_docs.call("doc_make_docx", {"path": "Documents/plain.txt:evil", "title": "t", "blocks": [{"type": "paragraph", "text": "x"}]}, str(pc))
    assert (pc / "Documents" / "plain.txt").read_text() == "hello"


def test_upload_refuses_keys_state_and_streams(pc):
    (pc / "Documents" / "credentials.json").write_text("{}")
    for name in ("AppData/Roaming/Smara/credentials.json", "Documents/credentials.json", "Documents/ok.pdf::$DATA"):
        with pytest.raises(ValueError):
            transfer.upload_file(str(pc), name)
    assert transfer.upload_file(str(pc), "Documents/ok.pdf").name == "ok.pdf"


def test_ocr_and_pdf_readers_refuse_state_and_hidden_parts(pc):
    (pc / "AppData/Roaming/Smara/page.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    (pc / ".CODEX").mkdir()
    (pc / ".CODEX" / "x.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    for name in ("AppData/Roaming/Smara/page.png", ".CODEX/x.png", "Documents/ok.png::$DATA"):
        with pytest.raises(native_documents.DocumentError):
            native_documents.read_document(str(pc), name)
    (pc / ".ssh" / "x.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    for name in (".ssh/x.pdf", "Documents/ok.pdf::$DATA"):
        with pytest.raises(native_documents.DocumentError):
            native_pdf.inspect_workspace_pdf(str(pc), name)
    assert native_documents.read_document(str(pc), "Documents/ok.png")


def test_excel_paths_refuse_state_keys_and_streams(pc):
    for name in ("AppData/Roaming/Smara/book.xlsx", ".ssh/book.xlsx", "Documents/book.xlsx:s"):
        with pytest.raises(ValueError):
            native_office._inside(str(pc), name)
    assert native_office._inside(str(pc), "Documents/book.xlsx") == (pc / "Documents" / "book.xlsx").resolve()
