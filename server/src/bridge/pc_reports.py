"""A short report from the owner's PC to the owner's own chat, not tied to a phone task: what the PC's client desk did today,
or what it needs the owner for.

The PC sends {key, text}. The key names the report (the desk's day, a routine's run), so a PC that sends it again after a
restart or a lost reply does not reach the owner twice. There is no recipient to choose: it goes only to the owner of the shop
the PC is signed in to, as an owner note, so quiet hours and WhatsApp's 24-hour window hold it the way they hold Smara's other
notes. A PC may send at most REPORTS_PER_DAY reports a day; more are refused, so a broken PC cannot flood the owner."""
import logging
import re

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from src.bridge.pc_tasks import _device, _owner
from src.loop.owner_channel import send_to_owner
from src.loop.whatsapp import text_message

log = logging.getLogger(__name__)
router = APIRouter(prefix="/bridge")

REPORTS_PER_DAY = 24
KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,119}$")
HEAD = "From your PC:"


class Report(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=3500)

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        if not KEY.match(value):
            raise ValueError("key: letters, digits and : . _ - only")
        return value

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("text is empty")
        return value


@router.post("/reports")
async def report(body: Report, request: Request, authorization: str | None = Header(default=None)):
    dev = await _device(request, authorization)
    app, tid = request.app, str(dev["tenant_id"])
    tenant = await _owner(app, tid)          # before the key is taken, so a shop without an owner yet can report later
    if tenant is None:
        raise HTTPException(status_code=404, detail="no owner")
    async with app.state.pool.connection() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('pc_reports:' || %s))", (tid,))   # one count per shop at a time
            seen = await (await conn.execute("SELECT 1 FROM pc_reports WHERE tenant_id = %s AND key = %s", (tid, body.key))).fetchone()
            if seen is not None:
                return {"ok": True, "repeat": True}
            today = (await (await conn.execute(
                "SELECT count(*) AS n FROM pc_reports WHERE tenant_id = %s AND created_at > now() - interval '1 day'", (tid,))).fetchone())["n"]
            if today >= REPORTS_PER_DAY:
                raise HTTPException(status_code=429, detail=f"at most {REPORTS_PER_DAY} reports a day")
            await conn.execute("INSERT INTO pc_reports (tenant_id, key, device_id) VALUES (%s, %s, %s)", (tid, body.key, dev["id"]))
    channel = await send_to_owner(app, tenant, text_message(tenant.owner_phone, f"{HEAD}\n\n{body.text}"), kind="owner_note")
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE pc_reports SET channel = %s WHERE tenant_id = %s AND key = %s", (channel, tid, body.key))
    return {"ok": True, "channel": channel}
