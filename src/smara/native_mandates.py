"""Mandates: a skill that has run cleanly a few times can run as a routine the owner approves once, on one card.

A skill (native_skills) is how an employee does a job; the model reads it every time, and every outward or irreversible step of
the job still asks the owner on its own card. Once the same skill has run cleanly GRADUATE_AFTER times in a row (the job finished,
every card in it was allowed, the owner sent no correction, and the skill did not change), code drafts a mandate from what those
runs really did (never from what the model says): which typed steps, which folders, which recipients (a client-book group, at the
addresses the owner gave), which message templates (by fingerprint), how many a run and a day, how large an amount, and which of
the skill's checks code can run on the figures. The draft is only an offer: one card the owner approves. It never starts by itself.

After the yes, a job of that employee that runs that skill asks nothing for a step code finds inside the card's scope, in the
owner's Auto mode. Everything else still asks, as without a mandate: a step or tool the card does not list, a recipient outside
the group or an address the owner never gave, changed message words, a folder it was not given, a count or amount over the limit,
a failed check, and every browser click, screen click and public post. Some steps no mandate ever covers (never_reason): money,
banking, OTPs, passwords and PINs, deleting or overwriting the owner's own files, credential stores.

Widening the scope needs the card again; narrowing it (lower limits, fewer folders or steps, a smaller group) takes effect at
once; the owner can pause or stop it any time. A changed skill needs the card again too. Every step a mandate answers goes to the
activity log and to the run ledger (native_routines' runs and run_items), one run per job.
"""
from __future__ import annotations

import contextlib
import csv
import datetime as dt
import io
import json
import math
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path

from .native_routines import NEVER_LABELS, RoutineStore, _hash, clean_segment, describe_segment, never_reason, recipient_problem, store_path

# Three clean runs in a row: one run is the lesson itself, two can be the same easy case twice, three show the same steps, folders,
# recipients and message holding up on different inputs. A monthly job (a CA's usual rhythm) reaches it in a quarter; waiting
# longer would keep the owner tapping the same cards for half a year. Any "no", correction or failure starts the count again.
GRADUATE_AFTER = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS mandates (
  id TEXT PRIMARY KEY, employee TEXT NOT NULL, skill TEXT NOT NULL, skill_name TEXT NOT NULL, skill_version INTEGER NOT NULL,
  skill_hash TEXT NOT NULL, scope TEXT NOT NULL, card TEXT NOT NULL, card_hash TEXT NOT NULL, state TEXT NOT NULL,
  approved_hash TEXT NOT NULL DEFAULT '', approved_at REAL, created REAL NOT NULL, updated REAL NOT NULL, learned_from TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS skill_runs (
  goal_id TEXT PRIMARY KEY, employee TEXT NOT NULL, skill TEXT NOT NULL, skill_name TEXT NOT NULL, skill_version INTEGER NOT NULL,
  skill_hash TEXT NOT NULL, workspace TEXT NOT NULL DEFAULT '', mandate_id TEXT NOT NULL DEFAULT '', state TEXT NOT NULL,
  started REAL NOT NULL, finished REAL, steps TEXT NOT NULL DEFAULT '[]', reads TEXT NOT NULL DEFAULT '[]',
  outputs TEXT NOT NULL DEFAULT '[]', overrides TEXT NOT NULL DEFAULT '[]');
"""
STATES = ("offered", "active", "paused", "declined", "revoked")

# The only steps a mandate can ever cover: typed tools whose whole effect code can see before it happens. A browser or screen
# click, a public post, a command, and every other tool are not here, so they ask on their own card as before.
COVERABLE = {("smara_crm", "crm_send"): "send", ("smara_crm", "crm_import"): "import", ("smara_computer", "excel_save"): "excel",
             ("files", "add"): "file"}
STEP_LABELS = {"send": "Send a client desk message", "import": "Read client or lead rows from a sheet into the client book",
               "excel": "Save a NEW Excel workbook (never over one of yours)", "file": "Save NEW files (never over one of yours)"}
LIMIT_KEYS = ("sends_per_run", "sends_per_day", "files_per_run", "amount_max")
MAX_LIMIT = 200
CHECK_KINDS = ("count", "total", "gstin", "nonblank")
TABLES = (".csv", ".xlsx", ".xlsm")
READERS = {("smara_docs", "table_calc"), ("smara_docs", "doc_read"), ("smara_docs", "writing_style")}
MAKERS = {"doc_make_xlsx": "path", "doc_make_docx": "path", "doc_make_pdf": "path", "doc_make_pptx": "path", "table_calc": "save_as", "writing_style": "save_as"}


def now_day_start(clock: float) -> float:
    return dt.datetime.combine(dt.date.fromtimestamp(clock), dt.time()).timestamp()


def skill_hash(skill: dict) -> str:
    """What the card shows of the skill: a change to any of it needs the owner's yes again."""
    return _hash(*(skill.get(k) for k in ("name", "when", "inputs", "steps", "checks", "output", "never")))


def place(path, workspace="") -> str:
    """The real, comparable location of a path (relative ones are inside the project)."""
    text = str(path or "").strip()
    if not text:
        return ""
    if not os.path.isabs(text):
        if not workspace:
            return ""
        text = os.path.join(str(workspace), text)
    return os.path.normcase(os.path.realpath(text))


def _under(where: str, folder: str) -> bool:
    return bool(where and folder) and (where == folder or where.startswith(folder.rstrip("\\/") + os.sep))


def unsafe_place(where: str, workspace="") -> bool:
    """A settings, key or program-data place, or Smara's own folders (settings, skills, routines): never a mandate's folder,
    whatever the runs did. A new file there could teach an employee something or change a setting without the owner."""
    from .native_ask_policy import secret_hit
    if not where or secret_hit(where):
        return True
    root = place(workspace) if workspace else ""
    if _under(where, root):
        return any(p.startswith(".") or p.lower() == "appdata" for p in Path(os.path.relpath(where, root)).parts)
    guarded = []
    try:
        from .native_profiles import state_path
        guarded.append(place(state_path().parent))
        from .native_skills import root as skills_root
        guarded.append(place(skills_root()))
    except Exception:  # noqa: BLE001 - the names below still apply
        pass
    guarded += [place(os.environ.get(name, "")) for name in ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "WINDIR", "PROGRAMFILES",
                                                              "PROGRAMFILES(X86)", "SMARA_NATIVE_HOME")]
    temp = place(os.environ.get("TEMP", ""))
    if any(_under(where, g) for g in guarded if g) and not _under(where, temp):
        return True
    return any(p.startswith(".") for p in Path(where).parts[1:])


def inside(where: str, folders, workspace="") -> bool:
    return bool(where) and not unsafe_place(where, workspace) and any(_under(where, f) for f in folders or [])


def folders_for(paths, workspace="") -> list[str]:
    """The folders a mandate is given, from where its clean runs really wrote: their shared parent when that is a real folder
    below the project or the PC (a month folder each time becomes the folder above), else each folder as it was."""
    dirs = sorted({os.path.dirname(p) for p in paths if p})
    if len(dirs) <= 1:
        return dirs
    common = os.path.commonpath(dirs)
    root = place(workspace) if workspace else ""
    home = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    too_wide = (Path(common).parent == Path(common) or common == home or common == root
                or (root and root.startswith(common.rstrip("\\/") + os.sep)))
    return dirs[:10] if too_wide else [common]


# ---------------------------------------------------------------------------------------------------------- code-run checks
def _norm(text: str) -> str:
    return re.sub(r"[\s_\-]+", " ", str(text or "").lower()).strip()


def _named(line: str, columns) -> list[str]:
    """Column names that the check's words mention, longest first."""
    words = " " + _norm(line) + " "
    hits = [c for c in columns if _norm(c) and " " + _norm(c) + " " in words]
    return sorted(hits, key=lambda c: -len(c))


EQUAL = re.compile(r"\b(equal|equals|same|match|matches|agree|agrees|tally|tallies)\b", re.I)


def typed_checks(lines, output_columns, source_columns) -> list[dict]:
    """The skill's checks that code can run on the figures, each kept with its own words. Others stay the employee's to do."""
    out = []
    for line in lines or []:
        text = str(line)
        if re.search(r"\bgstins?\b", text, re.I):
            column = next((c for c in output_columns if "gstin" in _norm(c).replace(" ", "")), "")
            if column:
                out.append({"kind": "gstin", "column": column, "text": text[:200]})
        elif re.search(r"\b(total|sum)\b", text, re.I) and EQUAL.search(text):
            named_out, named_source = _named(text, output_columns), _named(text, source_columns)
            if named_out and (named_source or named_out[0] in source_columns):
                source = next((c for c in named_source if c != named_out[0]), named_source[0] if named_source else named_out[0])
                out.append({"kind": "total", "column": named_out[0], "source_column": source, "text": text[:200]})
        elif re.search(r"\b(count|number of|rows?|entries|lines|invoices)\b", text, re.I) and EQUAL.search(text):
            out.append({"kind": "count", "text": text[:200]})
        elif re.search(r"\b(blank|empty|missing)\b", text, re.I):
            named_out = _named(text, output_columns)
            if named_out:
                out.append({"kind": "nonblank", "column": named_out[0], "text": text[:200]})
    return out[:10]


def table_of_file(path: str):
    """(columns, rows) of a CSV or Excel file, or None when it is not one code can read."""
    if not path or Path(path).suffix.lower() not in TABLES or not os.path.isfile(path):
        return None
    try:
        from .docs_table import read_rows
        return read_rows(Path(path))
    except Exception:  # noqa: BLE001 - an unreadable file is a check that cannot run, never a crash
        return None


def table_of_text(name: str, text: str):
    """(columns, rows) of a CSV a job is about to write, from the engine's own record of the new file's text."""
    if Path(str(name)).suffix.lower() != ".csv" or not isinstance(text, str) or not text.strip():
        return None
    lines = text.splitlines()
    if lines and all(line.startswith("+") for line in lines if line.strip()):
        lines = [line[1:] for line in lines]                     # a patch's added lines
    rows = list(csv.reader(io.StringIO("\n".join(lines))))
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if not rows:
        return None
    columns = [c.strip() for c in rows[0]]
    from .docs_table import _TOTAL_ROW
    body = [dict(zip(columns, row)) for row in rows[1:] if not (row and _TOTAL_ROW.fullmatch(str(row[0]).strip()))]
    return columns, body


def run_checks(checks, output, source) -> list[str]:
    """What failed, in plain words ([] when every check that can run here passed)."""
    from .docs_table import number
    from .export_core import gstin_ok
    if output is None:
        return []
    columns, rows = output
    failed = []
    for check in checks or []:
        kind = check.get("kind")
        if kind == "gstin":
            column = check.get("column") if check.get("column") in columns else next((c for c in columns if "gstin" in _norm(c).replace(" ", "")), "")
            if not column:
                failed.append("the file has no GSTIN column")
                continue
            bad = [str(r.get(column) or "").strip() for r in rows]
            bad = [g for g in bad if g and not gstin_ok(g.upper())]
            if bad:
                failed.append(f"{len(bad)} GSTIN(s) fail the check digit (first: {bad[0][:15]})")
        elif kind in ("nonblank", "total") and check.get("column") not in columns:
            failed.append(f"the file has no {check.get('column')} column")
        elif kind == "nonblank":
            blank = sum(1 for r in rows if not str(r.get(check["column"]) or "").strip())
            if blank:
                failed.append(f"{blank} row(s) have no {check['column']}")
        elif kind == "count" and source is not None:
            if len(rows) != len(source[1]):
                failed.append(f"{len(rows)} row(s) here, {len(source[1])} in the source")
        elif kind == "total" and source is not None and check.get("source_column") in source[0]:
            here = sum((number(r.get(check["column"])) or 0) for r in rows)
            there = sum((number(r.get(check["source_column"])) or 0) for r in source[1])
            if abs(float(here) - float(there)) > 1.0:
                failed.append(f"{check['column']} adds up to {float(here):,.2f} here, {check['source_column']} to {float(there):,.2f} in the source")
    return failed


def group_of(segments, clients) -> dict | None:
    """The client-book group a skill's runs wrote to: what every run's search asked for alike (30 Dec 2026: a real model searched
    "GST monthly" each time but once added "clients only"), narrowed to the kind of everyone actually written to. None when a run
    did not search, the searches share nothing, or someone written to is outside the group: then the card names the clients."""
    if not segments or any(not s for s in segments):
        return None
    common = {k: v for k, v in segments[0].items() if k != "client_ids" and all(s.get(k) == v for s in segments[1:])}
    if not common:
        return None
    try:
        from .crm_store import CrmStore
        from .native_routines import in_segment
        store = CrmStore()
        written = [store.client(c) for c in clients if c and store.exists(c)]
    except Exception:  # noqa: BLE001 - without the book, only the named clients
        return None
    if not written or len(written) != len([c for c in clients if c]):
        return None
    kinds = {c.get("kind") for c in written}
    if "kind" not in common and len(kinds) == 1 and kinds <= {"client", "lead"}:
        common["kind"] = kinds.pop()
    group = clean_segment(common)
    return group if group and all(in_segment(group, c) for c in written) else None


# ---------------------------------------------------------------------------------------------------------- the card
def make_card(skill: dict, scope: dict, employee_name: str, clean_runs: int) -> str:
    """The one card the owner approves: exactly what may happen without asking, and what still asks."""
    lines = [f"{employee_name} can run \"{skill['name']}\" as a routine. It has run cleanly {clean_runs} times in a row: you allowed every "
             "step and corrected nothing.", "", "From now on, a job for this skill does these steps WITHOUT asking you, inside these limits:"]
    steps = scope.get("steps") or []
    for kind in steps:
        if kind == "send":
            from . import crm_templates
            titles = "; ".join(f"\"{crm_templates.TEMPLATES[t]['title']}\"" for t in scope.get("templates") or {} if t in crm_templates.TEMPLATES)
            channels = " or ".join({"email": "email from your Gmail", "whatsapp": "WhatsApp (a link you tap to send)"}.get(c, c)
                                   for c in scope.get("channels") or [])
            lines.append(f"  - Send {titles} by {channels}  (OUTWARD: reaches the client)")
            lines.append(f"    To: {describe_segment(scope.get('segment') or {})}, only at the address you gave. Anyone else asks you first.")
            lines.append("    The words are fixed; if they change, it asks again. A client who replied since the last message asks you first.")
        else:
            lines.append(f"  - {STEP_LABELS[kind]}")
    if scope.get("folders"):
        lines.append("Folders (and the folders inside them): " + "; ".join(scope["folders"]))
    limits = scope.get("limits") or {}
    bits = []
    if limits.get("sends_per_run") is not None:
        bits.append(f"at most {limits['sends_per_run']} messages a job")
    if limits.get("sends_per_day") is not None:
        bits.append(f"{limits['sends_per_day']} a day")
    if limits.get("files_per_run") is not None:
        bits.append(f"at most {limits['files_per_run']} new files a job")
    if limits.get("amount_max") is not None:
        from .crm_templates import rupees
        bits.append(f"amounts up to {rupees(limits['amount_max'])}")
    if bits:
        lines.append("Limits: " + ", ".join(bits))
    if scope.get("checks"):
        lines.append("Checks code runs on each file before it counts as done (a failed check stops that file and asks you):")
        lines += [f"  - {c['text']}" for c in scope["checks"]]
    lines += ["", f"The skill it follows (version {skill.get('version', 1)}):"]
    lines += [f"  {i}. {step}" for i, step in enumerate(skill.get("steps") or [], 1)]
    lines += ["", "Still asks you every time: any step not listed above, browser and screen clicks, public posts, a new recipient, folder "
              "or message, a count or amount over the limit, a failed check, and " + ", ".join(NEVER_LABELS.values()) + ".",
              "Only in your Auto mode. You can pause, narrow or stop it any time; a wider scope or a changed skill needs this card again."]
    return "\n".join(lines)


def clean_scope(scope: dict, workspace="") -> dict:
    steps = sorted({s for s in scope.get("steps") or [] if s in STEP_LABELS})
    limits = {}
    for key in LIMIT_KEYS:
        value = (scope.get("limits") or {}).get(key)
        if value is None:
            continue
        if key == "amount_max":
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                raise ValueError("The amount limit must be a number")
            limits[key] = float(value)
        else:
            if type(value) is not int or not 0 <= value <= MAX_LIMIT:
                raise ValueError(f"Limits are whole numbers up to {MAX_LIMIT}")
            limits[key] = value
    if "sends_per_run" in limits and "sends_per_day" in limits:
        limits["sends_per_run"] = min(limits["sends_per_run"], limits["sends_per_day"])
    folders = []
    for folder in scope.get("folders") or []:
        where = place(folder, workspace)
        if not where or unsafe_place(where, workspace) or Path(where).parent == Path(where):
            raise ValueError("A routine's folder cannot be a whole drive, a settings folder or a key folder")
        folders.append(where)
    checks = [{k: str(v)[:200] for k, v in c.items() if k in ("kind", "column", "source_column", "text")}
              for c in scope.get("checks") or [] if isinstance(c, dict) and c.get("kind") in CHECK_KINDS]
    out = {"steps": steps, "folders": sorted(set(folders))[:10], "limits": limits, "checks": checks[:10]}
    if "send" in steps:
        out.update(templates=dict(sorted((scope.get("templates") or {}).items())),
                   channels=sorted({c for c in scope.get("channels") or [] if c in ("email", "whatsapp")}),
                   segment=clean_segment(scope.get("segment") or {}))
    return out


def narrower(old: dict, new: dict) -> bool:
    """True when `new` allows nothing that `old` did not."""
    if not set(new["steps"]) <= set(old["steps"]):
        return False
    if any(not any(_under(f, o) for o in old["folders"]) for f in new["folders"]):
        return False
    for key in LIMIT_KEYS:
        if key in old["limits"] and (key not in new["limits"] or new["limits"][key] > old["limits"][key]):
            return False
    if not set(new.get("templates") or {}).issubset(set(old.get("templates") or {})) or any(
            (new.get("templates") or {})[t] != (old.get("templates") or {}).get(t) for t in new.get("templates") or {}):
        return False
    if not set(new.get("channels") or []) <= set(old.get("channels") or []):
        return False
    a, b = old.get("segment") or {}, new.get("segment") or {}
    for key in ("kind", "gst"):
        if a.get(key) and b.get(key) != a[key]:
            return False
    if not set(a.get("tags") or []) <= set(b.get("tags") or []):
        return False
    if a.get("client_ids") and not (b.get("client_ids") and set(b["client_ids"]) <= set(a["client_ids"])):
        return False
    return all(c in new["checks"] for c in old["checks"])          # taking a check away lets more through


# ---------------------------------------------------------------------------------------------------------- the store
class MandateStore:
    def __init__(self, path: Path | None = None, clock=time.time):
        self.path = Path(path) if path else store_path()
        self.clock = clock
        self.ledger = RoutineStore(self.path, clock=clock)            # runs, run_items and the activity log
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=15000")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _view(row) -> dict:
        item = dict(row)
        item["scope"] = json.loads(item["scope"])
        item["learned_from"] = json.loads(item["learned_from"])
        item["name"] = item["skill_name"]
        return item

    def get(self, identity: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM mandates WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise ValueError("No such routine")
        return self._view(row)

    def all(self, employee: str = "", include_revoked: bool = False) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM mandates ORDER BY created").fetchall()
        return [self._view(r) for r in rows if (include_revoked or r["state"] != "revoked") and (not employee or r["employee"] == employee)]

    def for_skill(self, employee: str, skill: str) -> dict | None:
        """The skill's current mandate (offered, active, paused or declined), or None."""
        with self.connect() as db:
            row = db.execute("SELECT * FROM mandates WHERE employee=? AND skill=? AND state<>'revoked' ORDER BY created DESC LIMIT 1",
                             (employee, skill)).fetchone()
        return self._view(row) if row else None

    def active_for(self, employee: str, skill: dict) -> dict | None:
        """The approved mandate a job of this employee running this skill works under, or None (then every step asks as before)."""
        from .native_skills import slug
        found = self.for_skill(employee, slug(skill["name"]))
        if not found or found["state"] != "active" or found["skill_hash"] != skill_hash(skill):
            return None
        return found if found["approved_hash"] == _hash(found["scope"], found["skill_hash"]) else None

    # -------------------------------------------------------------------------------------------- the card and the owner's answers
    def approve(self, identity: str, card_hash: str, skill: dict | None = None) -> dict:
        """The owner's yes to the card they saw. Refused when the routine or its skill changed since that card was made."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM mandates WHERE id=?", (identity,)).fetchone()
            if row is None:
                raise ValueError("No such routine")
            if row["state"] in ("revoked",):
                raise ValueError("This routine was stopped for good; it is offered again after more clean runs")
            if card_hash != row["card_hash"]:
                raise ValueError("The routine changed after this card was shown; look at the new card")
            if skill is not None and skill_hash(skill) != row["skill_hash"]:
                raise ValueError("The skill changed after this card was made; ask for the new card")
            scope = json.loads(row["scope"])
            db.execute("UPDATE mandates SET state='active', approved_hash=?, approved_at=?, updated=? WHERE id=?",
                       (_hash(scope, row["skill_hash"]), self.clock(), self.clock(), identity))
        self.ledger.log("mandate_approved", identity, row["skill_name"], approval="owner")
        return self.get(identity)

    def set_state(self, identity: str, state: str) -> dict:
        """Pause, decline or stop: each takes effect at once and needs no card. Going back to work needs the card (approve)."""
        if state not in ("paused", "declined", "revoked"):
            raise ValueError("Pause, decline or stop a routine; to start it again approve its card")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM mandates WHERE id=?", (identity,)).fetchone()
            if row is None:
                raise ValueError("No such routine")
            if row["state"] == "revoked":
                raise ValueError("This routine was stopped for good")
            db.execute("UPDATE mandates SET state=?, updated=? WHERE id=?", (state, self.clock(), identity))
        self.ledger.log({"paused": "mandate_paused", "declined": "mandate_declined", "revoked": "mandate_revoked"}[state], identity,
                        row["skill_name"], approval="owner")
        return self.get(identity)

    def change(self, identity: str, change: dict, skill: dict, employee_name: str) -> dict:
        """Narrowing (lower limits, fewer folders, steps or templates, a smaller group) keeps it running at once. Anything wider
        makes a new card that needs the owner's yes; until then it does not run."""
        current = self.get(identity)
        if current["state"] == "revoked":
            raise ValueError("This routine was stopped for good")
        old = current["scope"]
        merged = {**old, "limits": {**old.get("limits", {}), **{k: v for k, v in (change.get("limits") or {}).items() if k in LIMIT_KEYS}}}
        for key in ("steps", "folders", "segment", "templates", "channels"):
            if key in change:
                merged[key] = change[key]
        if "templates" in change and isinstance(change["templates"], list):     # templates named only: their words as they are now
            from . import crm_templates
            merged["templates"] = {t: crm_templates.fingerprint(t) for t in change["templates"] if t in crm_templates.TEMPLATES}
        workspace = self.workspace_of(current)
        new = clean_scope(merged, workspace)
        narrow = narrower(clean_scope(old, workspace), new)
        card = make_card(skill, new, employee_name, len(current["learned_from"]))
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM mandates WHERE id=?", (identity,)).fetchone()
            state, approved = row["state"], row["approved_hash"]
            if narrow and state in ("active", "paused"):
                approved = _hash(new, row["skill_hash"])          # the earlier yes covers anything narrower
            elif not narrow:
                state, approved = "offered", ""
            db.execute("UPDATE mandates SET scope=?, card=?, card_hash=?, state=?, approved_hash=?, updated=? WHERE id=?",
                       (json.dumps(new), card, _hash(card), state, approved, self.clock(), identity))
        self.ledger.log("mandate_changed", identity, row["skill_name"], approval="owner",
                        outcome="narrower, in effect now" if narrow else "wider: needs your OK on the new card")
        return {**self.get(identity), "narrower": narrow}

    def skill_changed(self, employee: str, skill: dict, employee_name: str) -> dict | None:
        """The owner taught the skill again: its routine stops until they approve a card that shows the new steps."""
        from .native_skills import slug
        found = self.for_skill(employee, slug(skill["name"]))
        if not found or found["skill_hash"] == skill_hash(skill) or found["state"] == "declined":
            return None
        card = make_card(skill, found["scope"], employee_name, len(found["learned_from"]))
        with self.connect() as db:
            db.execute("UPDATE mandates SET skill_version=?, skill_hash=?, card=?, card_hash=?, state='offered', approved_hash='', updated=? WHERE id=?",
                       (int(skill.get("version") or 1), skill_hash(skill), card, _hash(card), self.clock(), found["id"]))
        self.ledger.log("mandate_changed", found["id"], skill["name"], outcome="the skill changed: needs your OK on the new card")
        return self.get(found["id"])

    def workspace_of(self, mandate: dict) -> str:
        """The project the routine was learned in (relative folders are read against it)."""
        for goal_id in mandate.get("learned_from") or []:
            run = self.run(goal_id)
            if run and run.get("workspace"):
                return run["workspace"]
        return ""

    # -------------------------------------------------------------------------------------------- skill runs (what graduation reads)
    def run(self, goal_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM skill_runs WHERE goal_id=?", (goal_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        for key in ("steps", "reads", "outputs", "overrides"):
            item[key] = json.loads(item[key])
        return item

    def start(self, goal_id: str, employee: str, skill: dict, workspace: str, mandate_id: str = "") -> dict:
        from .native_skills import slug
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO skill_runs(goal_id,employee,skill,skill_name,skill_version,skill_hash,workspace,mandate_id,state,started) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?)", (goal_id, employee, slug(skill["name"]), skill["name"], int(skill.get("version") or 1),
                                                       skill_hash(skill), str(workspace), mandate_id, "running", self.clock()))
            if mandate_id:
                db.execute("UPDATE skill_runs SET mandate_id=? WHERE goal_id=? AND mandate_id=''", (mandate_id, goal_id))
        return self.run(goal_id)

    def _append(self, goal_id: str, key: str, value, most: int = 300) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(f"SELECT {key} FROM skill_runs WHERE goal_id=?", (goal_id,)).fetchone()   # noqa: S608 - key is ours
            if row is None:
                return
            items = json.loads(row[key])
            if value not in items:
                items.append(value)
            db.execute(f"UPDATE skill_runs SET {key}=? WHERE goal_id=?", (json.dumps(items[-most:], default=str), goal_id))  # noqa: S608

    def note_step(self, goal_id: str, step: dict) -> None:
        self._append(goal_id, "steps", step)

    def note_read(self, goal_id: str, path: str) -> None:
        self._append(goal_id, "reads", path, 50)

    def note_output(self, goal_id: str, output: dict) -> None:
        self._append(goal_id, "outputs", output, 100)

    def override(self, goal_id: str, why: str) -> None:
        """The owner stepped in (a no, a correction): this run does not count toward a routine, and the count starts again."""
        self._append(goal_id, "overrides", why[:200], 20)
        with self.connect() as db:
            db.execute("UPDATE skill_runs SET state='overridden' WHERE goal_id=? AND state IN ('running','clean')", (goal_id,))

    def finish(self, goal_id: str, ended: str) -> dict | None:
        """The job ended: "done" (finished for the owner's review) or "failed". Returns the run as it is now."""
        run = self.run(goal_id)
        if run is None:
            return None
        state = "overridden" if run["overrides"] else "clean" if ended == "done" else "failed"
        with self.connect() as db:
            db.execute("UPDATE skill_runs SET state=?, finished=? WHERE goal_id=? AND state IN ('running','clean')", (state, self.clock(), goal_id))
        return self.run(goal_id)

    def streak(self, employee: str, skill: str, digest: str) -> list[dict]:
        """The clean runs in a row of this skill as it is now, newest first, back to the last that was not clean."""
        with self.connect() as db:
            rows = db.execute("SELECT goal_id, state, skill_hash, finished FROM skill_runs WHERE employee=? AND skill=? AND state<>'running' "
                              "ORDER BY COALESCE(finished, started) DESC", (employee, skill)).fetchall()
        out = []
        for row in rows:
            if row["state"] != "clean" or row["skill_hash"] != digest:
                break
            out.append(self.run(row["goal_id"]))
        return out

    # -------------------------------------------------------------------------------------------- graduation
    def offer(self, employee: str, skill: dict, employee_name: str) -> dict | None:
        """A drafted routine from the last clean runs, once there are GRADUATE_AFTER of them, or None. Never active: only an offer."""
        from .native_skills import slug
        if skill.get("built_in"):
            return None
        runs = self.streak(employee, slug(skill["name"]), skill_hash(skill))
        if len(runs) < GRADUATE_AFTER:
            return None
        current = self.for_skill(employee, slug(skill["name"]))
        if current and current["state"] in ("active", "paused") and current["skill_hash"] == skill_hash(skill):
            return None
        if current and current["state"] == "declined" and sum(1 for r in runs if (r["finished"] or 0) > current["updated"]) < GRADUATE_AFTER:
            return None                                       # said "not now": asked again only after as many new clean runs
        if current and current["state"] == "offered" and current["skill_hash"] == skill_hash(skill):
            return current
        scope = self.scope_from(runs[:GRADUATE_AFTER], skill)
        asked = any(step.get("by") == "owner" for run in runs[:GRADUATE_AFTER] for step in run["steps"])
        if not scope["steps"] or not (asked or scope["checks"]):
            return None                                       # nothing in it ever asked and code has no check to add: nothing to approve
        card = make_card(skill, scope, employee_name, len(runs))
        identity = "m_" + uuid.uuid4().hex[:12]
        now = self.clock()
        with self.connect() as db:
            if current:
                db.execute("UPDATE mandates SET state='revoked', updated=? WHERE id=? AND state IN ('offered','declined')", (now, current["id"]))
            db.execute("INSERT INTO mandates(id,employee,skill,skill_name,skill_version,skill_hash,scope,card,card_hash,state,created,updated,learned_from) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (identity, employee, slug(skill["name"]), skill["name"], int(skill.get("version") or 1),
                                                             skill_hash(skill), json.dumps(scope), card, _hash(card), "offered", now, now,
                                                             json.dumps([r["goal_id"] for r in runs[:GRADUATE_AFTER]])))
        self.ledger.log("mandate_offered", identity, skill["name"], outcome=f"after {len(runs)} clean runs; waits for the owner's card")
        return self.get(identity)

    def scope_from(self, runs: list[dict], skill: dict) -> dict:
        """What the clean runs really did, owner-approved step by step, as a scope. Only steps a mandate can cover go in."""
        from . import crm_templates
        kinds, files, sends_per_run, files_per_run, amounts = set(), [], [], [], []
        templates, channels, clients, segments = {}, set(), set(), []
        for run in runs:
            sends = made = 0
            for step in run["steps"]:
                kind = step.get("kind")
                if kind not in STEP_LABELS or not step.get("allowed"):
                    continue
                if kind == "send" and not step.get("fingerprint"):
                    continue          # no message was made (a mistyped client id, or nothing to say today): nothing went out
                kinds.add(kind)
                if kind == "send":
                    sends += 1
                    templates.setdefault(step.get("template"), set()).add(step.get("fingerprint"))
                    channels.add(step.get("channel"))
                    clients.add(step.get("client"))
                    amounts.append(float(step.get("amount") or 0))
                elif step.get("path"):
                    files.append(step["path"])
                    made += kind in ("file", "excel")
            sends_per_run.append(sends)
            files_per_run.append(made)
            found = [s.get("segment") for s in run["steps"] if s.get("kind") == "find"]
            segments.append(found[-1] if found else None)
        scope = {"steps": sorted(kinds), "limits": {}, "folders": folders_for(files, runs[0].get("workspace") or "")}
        room = lambda n: max(n + 2, math.ceil(n * 1.5))  # noqa: E731
        if "send" in kinds:
            # The words as they are now must be the words every run sent; a template whose words changed in between is left out.
            fixed = {t: crm_templates.fingerprint(t) for t, seen in templates.items()
                     if t in crm_templates.TEMPLATES and seen == {crm_templates.fingerprint(t)}}
            if not fixed or any(t in crm_templates.ALWAYS_ASK for t in fixed):
                kinds.discard("send")
                scope["steps"] = sorted(kinds)
            else:
                scope.update(templates=fixed, channels=sorted(c for c in channels if c), segment=group_of(segments, clients) or
                             {"client_ids": sorted(c for c in clients if c)})
                scope["limits"].update(sends_per_run=room(max(sends_per_run)), sends_per_day=room(max(sends_per_run)))
                if max(amounts or [0]):
                    scope["limits"]["amount_max"] = float(max(25000, -(-max(amounts) * 2 // 5000) * 5000))
        if kinds & {"file", "excel"}:
            scope["limits"]["files_per_run"] = room(max(files_per_run))
        scope["checks"] = self.checks_from(runs, skill)
        return clean_scope(scope, runs[0].get("workspace") or "")

    @staticmethod
    def checks_from(runs: list[dict], skill: dict) -> list[dict]:
        """The skill's checks that code can run, kept only if each held on every clean run's own files still on this PC."""
        pairs = [(o["path"], o.get("source", "")) for run in runs for o in run["outputs"] if o.get("path")]
        tables = [(table_of_file(out), table_of_file(src) if src else None) for out, src in pairs]
        tables = [(o, s) for o, s in tables if o is not None]
        if not tables:
            return []
        candidates = typed_checks(skill.get("checks") or [], tables[-1][0][0], tables[-1][1][0] if tables[-1][1] else [])
        sourced = all(s is not None for _o, s in tables)           # a count or total against the source is kept only if seen to hold
        return [c for c in candidates if (sourced or c["kind"] not in ("count", "total")) and all(not run_checks([c], o, s) for o, s in tables)]

    # -------------------------------------------------------------------------------------------- the ledger
    def counts(self, mandate_id: str, run_id: str) -> dict:
        day = now_day_start(self.clock())
        with self.ledger.connect() as db:
            run_sends = db.execute("SELECT COUNT(*) n FROM run_items WHERE run_id=? AND item LIKE 'send:%' AND state='done'", (run_id,)).fetchone()["n"]
            run_files = db.execute("SELECT COUNT(*) n FROM run_items WHERE run_id=? AND (item LIKE 'file:%' OR item LIKE 'excel:%') AND state='done'",
                                   (run_id,)).fetchone()["n"]
            day_sends = db.execute("SELECT COUNT(*) n FROM run_items i JOIN runs r ON r.id=i.run_id WHERE r.routine_id=? AND i.item LIKE 'send:%' "
                                   "AND i.state='done' AND i.updated>=?", (mandate_id, day)).fetchone()["n"]
        return {"sends_run": run_sends, "files_run": run_files, "sends_day": day_sends}


# ---------------------------------------------------------------------------------------------------------- one job
class JobSkill:
    """The skill a job runs, as code chose it when the job started, and the owner's approved routine for it, if any.

    It records what the job really did (for graduation) and answers, for a mandate, the cards it covers. Code decides; the model's
    own words about what it did are never read."""

    def __init__(self, store: MandateStore, goal_id: str, employee: str, skill: dict, workspace, mandate: dict | None):
        self.store, self.goal_id, self.employee, self.skill = store, goal_id, employee, skill
        self.workspace = str(workspace)
        self.mandate = mandate
        self.changes: dict[str, list] = {}           # fileChange item id -> its changes (the engine names only the id when it asks)
        self.asked: dict[str, dict] = {}              # our request id -> the step that went to the owner
        self.last_read = ""
        self.why = ""                                 # why the last card a routine could have covered still asks
        self.run_id = ""
        if mandate:
            run, _resumed = store.ledger.start_run({"id": mandate["id"], "name": mandate["skill_name"]}, goal_id)
            self.run_id = run["id"]

    @classmethod
    def for_job(cls, goal: dict, workspace, store: MandateStore | None = None) -> "JobSkill | None":
        """None when the job runs no skill: it is then asked about exactly as before."""
        spec = goal.get("spec") or {}
        if spec.get("plan"):
            return None                                   # a part of a split job does a piece, not the whole skill
        from . import native_skills
        from .native_agents import MANAGER_ID
        employee = spec.get("agent_id") or MANAGER_ID
        store = store or MandateStore()
        known = store.run(goal["id"])
        try:
            if known:
                skill = native_skills.find(employee, known["skill_name"])
            else:
                skill = native_skills.match(employee, str(spec.get("objective") or "").split("(Sent by the owner")[0])
        except ValueError:
            skill = None
        if not skill or skill.get("built_in"):
            return None
        if known and known["skill_hash"] != skill_hash(skill):
            mandate = None                                 # taught again since this job began: no routine covers it
        else:
            mandate = store.active_for(employee, skill)
        store.start(goal["id"], employee, skill, str(workspace), mandate["id"] if mandate else "")
        return cls(store, goal["id"], employee, skill, workspace, mandate)

    # -------------------------------------------------------------------------------------------- what the engine reports
    def observe(self, message: dict) -> None:
        try:
            self._observe(message)
        except Exception:  # noqa: BLE001 - a record that cannot be written only means a step will ask
            pass

    def _observe(self, message: dict) -> None:
        method, params = message.get("method"), message.get("params")
        if method not in ("item/started", "item/completed") or not isinstance(params, dict):
            return
        item = params.get("item") or {}
        if item.get("type") == "fileChange":
            if method == "item/started":
                self.changes[str(item.get("id"))] = [c for c in item.get("changes") or [] if isinstance(c, dict)]
                while len(self.changes) > 50:
                    self.changes.pop(next(iter(self.changes)))
            elif item.get("status") == "completed":
                for change in item.get("changes") or []:
                    if isinstance(change, dict) and (change.get("kind") or {}).get("type") == "add":
                        self.store.note_output(self.goal_id, {"path": place(change.get("path"), self.workspace), "source": self.last_read})
            return
        if item.get("type") != "mcpToolCall" or method != "item/completed" or item.get("status") not in ("completed", None):
            return
        server, tool, args = str(item.get("server") or ""), str(item.get("tool") or ""), item.get("arguments") or {}
        if not isinstance(args, dict):
            return
        if (server, tool) in READERS and args.get("path"):
            where = place(args["path"], self.workspace)
            if Path(where).suffix.lower() in TABLES:
                self.last_read = where
                self.store.note_read(self.goal_id, where)
        if server == "smara_docs" and tool in MAKERS and args.get(MAKERS[tool]):
            where = place(args[MAKERS[tool]], self.workspace)
            self.store.note_output(self.goal_id, {"path": where, "source": self.last_read})
            # A new file made by a tool that needs no card is still a step the job did: its folder and checks belong to the job.
            self.store.note_step(self.goal_id, {"kind": "file", "tool": tool, "path": where, "allowed": True, "by": "free"})
        if (server, tool) == ("smara_computer", "excel_save") and args.get("path"):
            self.store.note_output(self.goal_id, {"path": place(args["path"], self.workspace), "source": self.last_read})
        if (server, tool) == ("smara_crm", "crm_find"):
            self.store.note_step(self.goal_id, {"kind": "find", "segment": clean_segment(
                {k: args.get(k) for k in ("kind", "tags", "gst") if args.get(k)})})

    # -------------------------------------------------------------------------------------------- a card
    def step_of(self, message: dict) -> dict | None:
        """The step a card is about, in code's own terms, or None when no mandate could ever cover it."""
        method, params = message.get("method"), message.get("params") or {}
        if method == "item/fileChange/requestApproval":
            if params.get("grantRoot"):
                return None
            changes = self.changes.get(str(params.get("itemId")))
            if not changes:
                return None
            paths = [place(c.get("path"), self.workspace) for c in changes]
            if any((c.get("kind") or {}).get("type") != "add" or (c.get("kind") or {}).get("move_path") for c in changes) or not all(paths):
                return {"kind": "file_change", "paths": paths}
            return {"kind": "file", "paths": paths, "texts": [str(c.get("diff") or "") for c in changes]}
        if method != "mcpServer/elicitation/request":
            return None
        from .native_ask_policy import _plain_tool_request, asked_tool
        if not _plain_tool_request(params):
            return None
        server, tool = str(params.get("serverName") or ""), asked_tool(params)
        args = (params.get("_meta") or {}).get("tool_params") or {}
        if not isinstance(args, dict):
            return None
        kind = COVERABLE.get((server, tool))
        step = {"kind": kind or "other", "server": server, "tool": tool, "args": {k: args.get(k) for k in
                                                                               ("client", "template", "channel", "path", "workbook", "kind")}}
        if kind == "send":
            step.update(client=str(args.get("client") or ""), template=str(args.get("template") or ""), channel=str(args.get("channel") or ""))
        if kind in ("excel", "import"):
            step["path"] = place(args.get("path") or args.get("workbook"), self.workspace)
        return step

    def answer(self, message: dict, mode: str):
        """``(response, kind)`` when the approved routine covers this card, else None (it asks). Code decides, never the model."""
        if self.mandate is None or "id" not in message:
            return None
        step = self.step_of(message)
        if step is None or step["kind"] in ("other", "file_change"):
            verdict, why, item = "ask", "a step this routine does not have", ""
        else:
            verdict, why, item = self.judge(step, mode)
        self.why = why
        if verdict != "ok":
            # Every card the job shows while its routine runs is counted, so "N asked you" is the number of cards the owner saw.
            self.store.ledger.set_item(self.run_id, item or f"card:{message['id']}", "never" if verdict == "never" else "asked", why)
            self.store.ledger.log("mandate_asks", self.mandate["id"], self.mandate["skill_name"],
                                  detail={"step": step["kind"] if step else str(message.get("method") or ""), "why": why}, outcome="asks the owner")
            return None
        from .native_goal_runtime import approval_response
        self.store.ledger.set_item(self.run_id, item, "done", f"{step['kind']} under the routine")
        self.store.ledger.log("mandate_step", self.mandate["id"], self.mandate["skill_name"], approval="mandate",
                              detail={"step": step["kind"], "item": item, "goal": self.goal_id}, outcome="done without a card")
        self.store.note_step(self.goal_id, {**self._recorded(step), "allowed": True, "by": "mandate"})
        return {"id": message["id"], "result": approval_response(message["method"], message.get("params") or {}, True)}, "mandate_" + step["kind"]

    def judge(self, step: dict, mode: str) -> tuple[str, str, str]:
        """("ok" | "ask" | "never", why, the ledger's item key)."""
        mandate = self.store.get(self.mandate["id"])               # read fresh: a pause or a narrower scope applies at once
        if mode not in ("normal", "full"):
            return "ask", "you have Smara set to ask every step", ""
        if mandate["state"] != "active" or mandate["approved_hash"] != _hash(mandate["scope"], mandate["skill_hash"]):
            return "ask", "the routine is " + ("not approved in this form" if mandate["state"] == "active" else mandate["state"]), ""
        from . import native_skills
        try:
            if skill_hash(native_skills.find(self.employee, self.skill["name"])) != mandate["skill_hash"]:
                return "ask", "the skill changed since you approved the routine", ""
        except ValueError:
            return "ask", "the skill was forgotten", ""
        scope, kind = mandate["scope"], step["kind"]
        if kind not in scope["steps"]:
            return "ask", f"a step this routine does not have ({STEP_LABELS.get(kind, kind)})", ""
        reason = never_reason({"tool": step.get("tool") or "", **{k: v for k, v in (step.get("args") or {}).items() if k != "client"}})
        if reason:
            return "never", NEVER_LABELS[reason], ""
        counts = self.store.counts(mandate["id"], self.run_id)
        limits = scope.get("limits") or {}
        if kind == "send":
            return self._send(step, scope, limits, counts)
        if kind == "file":
            for where in step["paths"]:
                if not inside(where, scope["folders"], self.workspace):
                    return "ask", "a folder it was not given", "file:" + where
                if os.path.lexists(where):
                    return "never", NEVER_LABELS["originals"], "file:" + where
            item = "file:" + step["paths"][0]
            if self.store.ledger.item_state(self.run_id, item) != "done" and limits.get("files_per_run") is not None \
                    and counts["files_run"] + len(step["paths"]) > limits["files_per_run"]:
                return "ask", "more new files than the limit for one job", item
            for where, text in zip(step["paths"], step["texts"]):
                failed = run_checks(scope.get("checks"), table_of_text(where, text), table_of_file(self.last_read))
                if failed:
                    return "ask", "a check failed: " + "; ".join(failed), "file:" + where
            return "ok", "", item
        where = step.get("path") or ""
        if not where or not inside(where, scope["folders"], self.workspace):
            return "ask", "a folder it was not given", (kind + ":" + where) if where else ""
        if kind == "excel":
            from .native_ask_policy import routine_excel_save
            if os.path.lexists(where) and routine_excel_save({"_meta": {"tool_params": {"path": where}}}, self.workspace) != "own_file":
                return "never", NEVER_LABELS["originals"], "excel:" + where
            if self.store.ledger.item_state(self.run_id, "excel:" + where) != "done" and limits.get("files_per_run") is not None \
                    and counts["files_run"] >= limits["files_per_run"]:
                return "ask", "more new files than the limit for one job", "excel:" + where
            return "ok", "", "excel:" + where
        if kind == "import":
            if not os.path.isfile(where):
                return "ask", "the sheet is not there", "import:" + where
            failed = run_checks([c for c in scope.get("checks") or [] if c["kind"] in ("nonblank", "gstin")], table_of_file(where), None)
            if failed:
                return "ask", "a check failed: " + "; ".join(failed), "import:" + where
            return "ok", "", "import:" + where
        return "ask", "a step this routine does not have", ""

    def _send(self, step: dict, scope: dict, limits: dict, counts: dict) -> tuple[str, str, str]:
        from .crm_desk import compose
        from .crm_store import CrmStore
        crm = CrmStore()
        if not crm.exists(step["client"]):
            return "ask", "a client the book does not have", ""
        message = compose(crm, step["template"], step["client"], channel=step["channel"])
        item = f"send:{step['client']}:{step['template']}"
        if message is None:
            return "ok", "", item                              # the tool sends nothing: nothing to say to this client today
        templates = scope.get("templates") or {}
        if step["template"] not in templates:
            return "ask", "a message this routine was not given", item
        if templates[step["template"]] != message["fingerprint"]:
            return "ask", "the message's words changed since you approved the routine", item
        if message["channel"] not in (scope.get("channels") or []):
            return "ask", f"a new way of sending ({message['channel']})", item
        problem = recipient_problem(scope.get("segment") or {}, {"client": message["client"], "contact": message["contact"],
                                                                  "recipient": message["recipient"]})
        if problem:
            return "ask", problem, item
        replied = crm.last_reply_after_last_message(message["client"]["id"])
        if replied:
            return "ask", "the client replied since the last message: " + str(replied)[:120], item
        if limits.get("amount_max") is not None and message["amount"] > limits["amount_max"]:
            return "ask", "an amount over the limit", item
        if self.store.ledger.item_state(self.run_id, item) == "done":
            return "ok", "", item                              # the same message again: the client desk sends it once
        if limits.get("sends_per_run") is not None and counts["sends_run"] >= limits["sends_per_run"]:
            return "ask", "more messages than the limit for one job", item
        if limits.get("sends_per_day") is not None and counts["sends_day"] >= limits["sends_per_day"]:
            return "ask", "more messages than the limit for one day", item
        return "ok", "", item

    # -------------------------------------------------------------------------------------------- the owner's answers
    def _recorded(self, step: dict) -> dict:
        """A step as the graduation record keeps it: what it was and where it went, never the text of a file or message."""
        out = {"kind": step["kind"], "tool": step.get("tool", "")}
        if step["kind"] == "send":
            try:
                from .crm_desk import compose
                from .crm_store import CrmStore
                message = compose(CrmStore(), step["template"], step["client"], channel=step["channel"])
            except (OSError, ValueError, KeyError):
                message = None
            out.update(client=step["client"], template=step["template"], channel=(message or {}).get("channel") or step["channel"],
                       fingerprint=(message or {}).get("fingerprint", ""), amount=(message or {}).get("amount", 0))
        if step.get("path"):
            out["path"] = step["path"]
        return out

    def went_to_owner(self, request_id: str, message: dict) -> None:
        """A card went to the owner; remember it, to learn from the answer."""
        try:
            step = self.step_of(message)
            if step is None:
                method = str(message.get("method") or "")
                step = {"kind": "other", "tool": method}
            self.asked[request_id] = step
        except Exception:  # noqa: BLE001
            pass

    def answered(self, request_id: str, response: dict) -> None:
        """The owner's answer to a card: a yes is a step the owner approved; a no means this run does not count."""
        step = self.asked.pop(request_id, None)
        if step is None:
            return
        result = (response or {}).get("result") or {}
        allowed = result.get("action") == "accept" or result.get("decision") in ("accept", "acceptForSession") or bool(result.get("permissions"))
        try:
            if not allowed:
                self.store.override(self.goal_id, f"you said no to: {step.get('tool') or step['kind']}")
                return
            if step["kind"] == "file":
                for where in step["paths"]:
                    self.store.note_step(self.goal_id, {"kind": "file", "path": where, "allowed": True, "by": "owner"})
                return
            self.store.note_step(self.goal_id, {**self._recorded(step), "allowed": True, "by": "owner"})
        except Exception:  # noqa: BLE001
            pass

    def auto(self, message: dict, kind: str) -> None:
        """A card Smara answered by its general rules (a new workbook in the project ...): still a step the job really did."""
        try:
            step = self.step_of(message)
            if step and step["kind"] in STEP_LABELS and not kind.startswith("mandate_"):
                self.store.note_step(self.goal_id, {**self._recorded(step), "allowed": True, "by": "auto"})
        except Exception:  # noqa: BLE001
            pass

    def feedback(self, texts) -> None:
        if texts:
            self.store.override(self.goal_id, "you corrected it: " + str(texts[0])[:120])

    def finish(self, state: str) -> str:
        """The job's cycle ended in `state`. Returns words for the owner, added to the job's report ("" when there is nothing)."""
        try:
            return self._finish(state)
        except Exception:  # noqa: BLE001 - the job's own result matters more than this note
            return ""

    def _finish(self, state: str) -> str:
        if state not in ("ready_for_review", "completed", "blocked"):
            return ""
        notes = []
        if self.mandate:
            failed = self.final_checks()
            if failed:
                self.store.override(self.goal_id, "a check failed")
                notes.append("Checks that failed (these files need your look before use): " + "; ".join(failed))
            summary = self.store.ledger.finish_run(self.run_id, "; ".join(failed))
            notes.insert(0, f"Done under the routine \"{self.mandate['skill_name']}\": {summary['done']} step(s) without a card, "
                            f"{summary['asked']} asked you.")
        run = self.store.finish(self.goal_id, "done" if state in ("ready_for_review", "completed") else "failed")
        if run and run["state"] == "clean":
            from . import native_skills
            native_skills.record_success(self.employee, self.skill["name"])
            offered = self.store.offer(self.employee, self.skill, employee_display(self.employee))
            if offered and offered["state"] == "offered":
                notes.append(f"\"{self.skill['name']}\" has now run cleanly {len(self.store.streak(self.employee, offered['skill'], offered['skill_hash']))} "
                             "times in a row. It can run as a routine within fixed limits, asking you only for anything new: say \"show the "
                             f"routine card for {self.skill['name']}\" to see exactly what it would do, and approve it once if you like it.")
        return "\n".join(notes)

    def final_checks(self) -> list[str]:
        """Code's checks on every file this job made in the routine's folders, with whatever tool made it."""
        scope = self.store.get(self.mandate["id"])["scope"]
        if not scope.get("checks"):
            return []
        run = self.store.run(self.goal_id) or {"outputs": []}
        failed = []
        for output in run["outputs"]:
            where = output.get("path") or ""
            if not inside(where, scope["folders"], self.workspace):
                continue
            problems = run_checks(scope["checks"], table_of_file(where), table_of_file(output.get("source") or ""))
            item = "check:" + where
            if problems:
                failed.append(f"{Path(os.path.realpath(where)).name}: " + "; ".join(problems))       # the name as the owner wrote it
                self.store.ledger.set_item(self.run_id, item, "failed", "; ".join(problems))      # named in the report, not a card
            else:
                self.store.ledger.set_item(self.run_id, item, "checked", "checks passed")
        return failed


def employee_display(agent_id: str) -> str:
    try:
        from .native_agents import roster
        from .native_management import settings_path
        from .native_profiles import read_object
        agent = next((a for a in roster(read_object(settings_path())) if a["id"] == agent_id), None)
        return agent["name"] if agent else "Smara"
    except Exception:  # noqa: BLE001
        return "Smara"


def view(mandate: dict) -> dict:
    return {k: mandate[k] for k in ("id", "employee", "skill_name", "skill_version", "state", "card", "card_hash", "scope", "approved_at", "updated")}
