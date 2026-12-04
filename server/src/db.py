import os
import re
from pathlib import Path

import psycopg
from psycopg.adapt import PyFormat
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


# Half an emoji. Text from outside (a web page cut to length in the browser, a file, an API) can end in the middle of a
# character that needs two UTF-16 halves; Python keeps the lone half, as a raw character or, after json.dumps, as a \udXXX
# escape. Postgres accepts neither, so one such page used to fail the whole save of a conversation (and the save that marks
# it failed). Every string the app sends to Postgres goes through the dumpers below: a lone half becomes U+FFFD, and whole
# characters and everything else stay as they are.
_ESC = re.compile(r"\\\\|\\u[dD][89abAB][0-9a-fA-F]{2}|\\u[dD][c-fC-F][0-9a-fA-F]{2}")


def _is_high(token: str) -> bool:
    return token[1] == "u" and token[3] in "89abAB"


def _clean_escapes(s: str) -> str:
    out, last, ms, i = [], 0, list(_ESC.finditer(s)), 0
    while i < len(ms):
        m, t = ms[i], ms[i].group()
        if t == "\\\\":                                     # an escaped backslash: what follows it is plain text
            i += 1
            continue
        nxt = ms[i + 1] if i + 1 < len(ms) else None
        if _is_high(t) and nxt and nxt.start() == m.end() and nxt.group() != "\\\\" and not _is_high(nxt.group()):
            i += 2                                          # a whole pair
            continue
        out += [s[last:m.start()], "\\ufffd"]
        last, i = m.end(), i + 1
    return "".join(out) + s[last:] if out else s


def clean_text(s: str) -> str:
    """The same text with any lone UTF-16 half (raw or as a JSON escape) replaced, so Postgres will take it."""
    try:
        s.encode("utf-8")
    except UnicodeEncodeError:
        s = s.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return _clean_escapes(s) if ("\\ud" in s or "\\uD" in s) else s


def _safe(base):
    class Safe(psycopg.adapt.Dumper):                     # wraps psycopg's own dumper (a compiled class, so not subclassable)
        oid, format = base.oid, base.format

        def __init__(self, cls, context=None):
            super().__init__(cls, context)
            self._inner = base(cls, context)

        def dump(self, obj):
            return self._inner.dump(clean_text(obj))
    Safe.__name__ = Safe.__qualname__ = "Safe" + base.__name__
    return Safe


for _fmt in (PyFormat.BINARY, PyFormat.TEXT):             # text last: it stays the default, as in psycopg
    _base = psycopg.adapters.get_dumper(str, _fmt)
    if not _base.__name__.startswith("Safe"):
        psycopg.adapters.register_dumper(str, _safe(_base))


async def open_pool(database_url: str) -> AsyncConnectionPool:
    pool = AsyncConnectionPool(
        database_url, kwargs={"row_factory": dict_row}, open=False, min_size=2, max_size=int(os.environ.get("DB_POOL_MAX", "16")), timeout=20
    )
    await pool.open()
    return pool


# The agent's read-only SQL runs as smara_agent_ro with a row filter keyed on the setting smara.tenant_id. A query that could call
# set_config() could point that filter at another shop, so nobody but the app's own role may call it (and the other functions that
# act on the server or on other sessions). The app sets the filter BEFORE it drops to the read-only role (see tools.query_ledger_sql).
AGENT_LOCKDOWN = """
REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION pg_catalog.pg_terminate_backend(integer, bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION pg_catalog.pg_cancel_backend(integer) FROM PUBLIC;
"""


async def migrate(pool: AsyncConnectionPool) -> list[str]:
    """Apply unapplied migrations/*.sql in filename order; return applied names."""
    applied: list[str] = []
    async with pool.connection() as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        # Serialize concurrent starters.
        await conn.execute("SELECT pg_advisory_xact_lock(727001)")
        cur = await conn.execute("SELECT name FROM schema_migrations")
        done = {row["name"] for row in await cur.fetchall()}
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if path.name in done:
                continue
            await conn.execute(path.read_text(encoding="utf-8"))
            await conn.execute(
                "INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,)
            )
            applied.append(path.name)
        await conn.execute(AGENT_LOCKDOWN)       # every start, not once: it must hold even after a restore or an upgrade
    return applied
