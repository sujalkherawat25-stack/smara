"""When the owner's PC is off, Hosted says what it is missing.

Routines and triggers run on the owner's PC, inside Smara for Windows. The PC sends Hosted the list of what it does by itself: each
routine's name and next due time, and the names of the triggers it watches (PUT /bridge/schedule, the whole list each time, only
names and times). When a routine's due time has passed by GRACE and the PC has not been seen since that time, the owner gets one
note in their own chat saying what did not run and that it runs once when Smara is open on the PC again (both kinds of routine
on the PC catch up once, with the latest missed run). Nothing is run here and nothing goes to anyone but the owner.

At most one such note per shop per QUIET_FOR, so a PC left off over a weekend does not keep messaging; the owner's quiet hours
hold it like any other note."""
import logging
import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, Field, field_validator

from src.bridge.pc_tasks import _device, _owner
from src.loop.owner_channel import send_to_owner
from src.loop.whatsapp import text_message

log = logging.getLogger(__name__)
router = APIRouter(prefix="/bridge")

MAX_ITEMS = 60
GRACE = timedelta(minutes=15)          # a PC that was asleep a moment wakes and catches up by itself; no note for that
OLDEST = timedelta(days=2)             # due times older than this were known before the PC went quiet for good: not reported
QUIET_FOR = timedelta(hours=6)
KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,79}$")
IST = timezone(timedelta(hours=5, minutes=30))


class Item(BaseModel):
    key: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=100)
    kind: str
    due_at: float | None = None

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        if not KEY.match(value):
            raise ValueError("key: letters, digits and : . _ - only")
        return value

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = re.sub(r"\s+", " ", value).strip()
        if not value:
            raise ValueError("name is empty")
        return value

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        if value not in ("routine", "trigger"):
            raise ValueError("kind: routine or trigger")
        return value


class Schedule(BaseModel):
    items: list[Item] = Field(max_length=MAX_ITEMS)


@router.put("/schedule")
async def put_schedule(body: Schedule, request: Request, authorization: str | None = Header(default=None)):
    dev = await _device(request, authorization)
    tid = str(dev["tenant_id"])
    items = {i.key: i for i in body.items}
    async with request.app.state.pool.connection() as conn:
        async with conn.transaction():
            await conn.execute("DELETE FROM pc_schedule WHERE tenant_id = %s AND NOT (key = ANY(%s::text[]))", (tid, list(items)))
            for item in items.values():
                due = datetime.fromtimestamp(item.due_at, timezone.utc) if item.due_at else None
                await conn.execute(
                    """INSERT INTO pc_schedule (tenant_id, key, name, kind, due_at) VALUES (%s, %s, %s, %s, %s)
                       ON CONFLICT (tenant_id, key) DO UPDATE SET name = EXCLUDED.name, kind = EXCLUDED.kind,
                           due_at = EXCLUDED.due_at, updated_at = now()""", (tid, item.key, item.name, item.kind, due))
    return {"ok": True, "items": len(items)}


def _when(value: datetime) -> str:
    local = value.astimezone(IST)
    return f"{local.strftime('%I:%M %p').lstrip('0').lower()}, {local.day} {local.strftime('%b')}"


def note(missed: list[dict], watching: list[str]) -> str:
    lines = ["Smara wasn't running on your PC (it may be off or asleep), so these did not run:"]
    lines += [f"• {m['name']} (due {_when(m['due_at'])})" for m in missed[:8]]
    if len(missed) > 8:
        lines.append(f"…and {len(missed) - 8} more")
    if watching:
        lines.append("It is also not watching for: " + "; ".join(watching[:5]) + ("…" if len(watching) > 5 else "") + ".")
    lines.append("Each one runs once as soon as Smara is open on the PC again. Nothing was done in their place.")
    return "\n".join(lines)


async def alert_missed(app, now: datetime) -> int:
    """One scheduler pass: a note to each owner whose PC missed a routine. Returns how many notes went out."""
    pool = app.state.pool
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            """SELECT s.tenant_id, s.key, s.name, s.due_at FROM pc_schedule s
                WHERE s.kind = 'routine' AND s.due_at <= %(cutoff)s AND s.due_at > %(oldest)s
                  AND s.alerted_for IS DISTINCT FROM s.due_at
                  AND EXISTS (SELECT 1 FROM bridge_devices d WHERE d.tenant_id = s.tenant_id AND d.revoked_at IS NULL)
                  AND NOT EXISTS (SELECT 1 FROM bridge_devices d WHERE d.tenant_id = s.tenant_id AND d.revoked_at IS NULL
                                    AND d.last_seen_at >= s.due_at)
                  AND NOT EXISTS (SELECT 1 FROM pc_schedule q WHERE q.tenant_id = s.tenant_id AND q.alerted_at > %(quiet)s)
                ORDER BY s.tenant_id, s.due_at""",
            {"cutoff": now - GRACE, "oldest": now - OLDEST, "quiet": now - QUIET_FOR})).fetchall()
    by_shop: dict[str, list[dict]] = {}
    for row in rows:
        by_shop.setdefault(str(row["tenant_id"]), []).append(row)
    sent = 0
    for tid, missed in by_shop.items():
        try:
            tenant = await _owner(app, tid)
            if tenant is None:
                continue
            async with pool.connection() as conn:
                watching = [r["name"] for r in await (await conn.execute(
                    "SELECT name FROM pc_schedule WHERE tenant_id = %s AND kind = 'trigger' ORDER BY name", (tid,))).fetchall()]
                async with conn.transaction():
                    for m in missed:     # marked first: a failed send is logged, never repeated every minute
                        await conn.execute("UPDATE pc_schedule SET alerted_for = due_at, alerted_at = %s WHERE tenant_id = %s AND key = %s",
                                           (now, tid, m["key"]))
            await send_to_owner(app, tenant, text_message(tenant.owner_phone, note(missed, watching)), kind="owner_note")
            sent += 1
        except Exception:
            log.exception("missed-routine note failed")
    return sent
