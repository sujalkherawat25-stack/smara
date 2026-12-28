"""What holds for every business app: one kind of error, and a ledger that keeps a save from happening twice."""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path


class BizError(ValueError):
    """An answer the agent can act on. `retry_safe`: the same call may simply be made again."""

    def __init__(self, code: str, message: str, retry_safe: bool = False, **details):
        super().__init__(message)
        self.code, self.message, self.retry_safe, self.details = code, message, retry_safe, details

    def public(self) -> dict:
        return {"error": self.code, "message": self.message, "retry_safe": self.retry_safe, **self.details}


class NoAnswer(Exception):
    """A write was sent and no answer came back: it may or may not have been saved."""


def digits10(value) -> str:
    """The last ten digits of an Indian phone number however it is written, or "" when there are fewer."""
    found = re.sub(r"\D", "", str(value or ""))
    return found[-10:] if len(found) >= 10 else ""


def digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def save_key(org: str, entity: str, who: str, source_ref: str) -> str:
    """The name of one piece of work, made by code from what it is, so the same enquiry gives the same key in any chat on any day."""
    return "SM-" + digest(org, entity, who, " ".join(source_ref.split()).casefold())[:16].upper()


STATES = ("sending", "done", "failed", "unknown")


class Ledger:
    """One row per save, written BEFORE the request goes out, so a crash or a lost line leaves a trace. Rows are never removed; each
    carries the previous row's hash, which makes a later edit noticeable (it does not prevent one)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS ops (n INTEGER PRIMARY KEY, op_id TEXT UNIQUE, org TEXT, entity TEXT, action TEXT, key TEXT,
                source_ref TEXT, content TEXT, record_id TEXT, before TEXT, after_version TEXT, asked_by TEXT, state TEXT, error TEXT,
                created REAL, updated REAL, previous TEXT, hash TEXT)""")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_create ON ops (org, key) WHERE action = 'create' AND state != 'failed'")

    @contextlib.contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    def begin(self, org, entity, action, key, source_ref, content, asked_by="", record_id="", before=None) -> dict | None:
        """The new row, or None when another chat has just started the same create."""
        op_id = "op_" + uuid.uuid4().hex[:12]
        now = time.time()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                last = db.execute("SELECT hash FROM ops ORDER BY n DESC LIMIT 1").fetchone()
                previous = last["hash"] if last else ""
                db.execute("INSERT INTO ops (op_id,org,entity,action,key,source_ref,content,record_id,before,after_version,asked_by,state,error,created,updated,previous,hash) "
                           "VALUES (?,?,?,?,?,?,?,?,?,'',?,'sending','',?,?,?,?)",
                           (op_id, org, entity, action, key, source_ref, content, record_id, json.dumps(before, ensure_ascii=False, default=str), asked_by, now, now, previous,
                            digest(previous, op_id, org, entity, action, key, source_ref, content, record_id, now)))
                db.execute("COMMIT")
            except sqlite3.IntegrityError:
                db.execute("ROLLBACK")
                return None
        return self.get(op_id)

    def finish(self, op_id: str, state: str, record_id: str = "", version: str = "", error: str = "") -> None:
        if state not in STATES:
            raise ValueError(state)
        with self._db() as db:
            db.execute("UPDATE ops SET state=?, record_id=CASE WHEN ?='' THEN record_id ELSE ? END, after_version=?, error=?, updated=? WHERE op_id=?",
                       (state, record_id, record_id, version, error[:300], time.time(), op_id))

    def get(self, op_id: str) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT * FROM ops WHERE op_id=?", (op_id,)).fetchone()
        return dict(row) if row else None

    def find(self, org: str, key: str) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT * FROM ops WHERE org=? AND key=? AND action='create' AND state!='failed'", (org, key)).fetchone()
        return dict(row) if row else None

    def unfinished(self, org: str = "") -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM ops WHERE state IN ('sending','unknown') AND (?='' OR org=?) ORDER BY n DESC LIMIT 20", (org, org)).fetchall()
        return [dict(row) for row in rows]

    def undone(self, op_id: str) -> bool:
        with self._db() as db:
            return db.execute("SELECT 1 FROM ops WHERE action='undo' AND key=? AND state='done'", (op_id,)).fetchone() is not None
