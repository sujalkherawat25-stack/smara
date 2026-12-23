"""A person's own document formats: the look they liked, saved by name, used by make_document from then on.

A format is a style (report, letter, invoice, certificate, flyer, timetable, minimal) plus a look: main colour, font, page size and
turn, letterhead name and line, footer, a frame, and their logo. It is saved when the person says they like a document or want
theirs to look a certain way, or learned from a sample they sent (pdf_engine.look reads the colour, font, letterhead and logo
from a PDF; a photo gives its colour). One format can be the default: every document they ask for is made that way unless they
say otherwise. Stored per tenant in doc_formats (migration 053); the logo is kept there because chat files do not last.
"""
import json
import re

from src.agent import actions
from src.box.sandbox import safe_name

STYLES = ("report", "letter", "invoice", "certificate", "flyer", "timetable", "minimal")
MAX_FORMATS = 12
MAX_LOGO = 1024 * 1024
NAME_RE = re.compile(r"[a-z0-9-]{1,40}")
_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_COLOURS = {"red": "#c62828", "blue": "#1f4e9c", "navy": "#12306a", "green": "#1e7b45", "teal": "#0e5c63", "orange": "#d9581f",
            "maroon": "#8a1c3a", "purple": "#5b2a86", "black": "#222222", "grey": "#4a5560", "gray": "#4a5560", "pink": "#b8336a",
            "brown": "#7a4a22", "gold": "#a67c00"}
PICTURE_MAGIC = ((b"\x89PNG", "png"), (b"\xff\xd8", "jpg"), (b"GIF8", "gif"), (b"RIFF", "webp"))


def name_of(value) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")[:40]


def clean_look(look, style=None) -> tuple[dict, list[str]]:
    """Only known keys with sane values; what was dropped is said, so the model can fix it."""
    look = look if isinstance(look, dict) else {}
    out, dropped = {}, []
    for k, v in look.items():
        if v is None or v == "":
            continue
        if k == "accent" or k == "color" or k == "colour":
            c = _COLOURS.get(str(v).strip().lower(), str(v).strip())
            c = c if c.startswith("#") else "#" + c
            if _HEX.fullmatch(c):
                out["accent"] = c.lower()
            else:
                dropped.append(f"colour {v!r} (give #RRGGBB or a plain colour name)")
        elif k == "font":
            if str(v).lower() in ("serif", "sans"):
                out["font"] = str(v).lower()
            else:
                dropped.append(f"font {v!r} (serif or sans)")
        elif k in ("landscape", "border"):
            out[k] = bool(v)
        elif k == "page":
            if str(v).upper() in ("A4", "A5", "A3", "LETTER"):
                out["page"] = str(v).upper().replace("LETTER", "Letter")
            else:
                dropped.append(f"page {v!r} (A4, A5, A3 or Letter)")
        elif k in ("letterhead", "line", "footer"):
            out[k] = " ".join(str(v).split())[:160 if k != "letterhead" else 80]
        elif k == "style":
            if v in STYLES:
                out["style"] = v
            else:
                dropped.append(f"style {v!r}")
        elif k == "logo":
            out["logo"] = str(v)
        else:
            dropped.append(k)
    if style in STYLES:
        out["style"] = style
    return out, dropped


def picture_kind(data: bytes) -> str | None:
    for magic, ext in PICTURE_MAGIC:
        if data.startswith(magic) and (ext != "webp" or data[8:12] == b"WEBP"):
            return ext
    return None


async def get(pool, tenant_id: str, name: str | None) -> dict | None:
    """The named format, or the default one when name is None. None when there is none (or name is 'none')."""
    if name is not None and name_of(name) in ("", "none", "no", "plain"):
        return None
    async with pool.connection() as conn:
        if name is None:
            row = await (await conn.execute("SELECT * FROM doc_formats WHERE tenant_id = %s AND is_default", (tenant_id,))).fetchone()
        else:
            row = await (await conn.execute("SELECT * FROM doc_formats WHERE tenant_id = %s AND name = %s",
                                            (tenant_id, name_of(name)))).fetchone()
        if row:
            await conn.execute("UPDATE doc_formats SET uses = uses + 1 WHERE tenant_id = %s AND name = %s", (tenant_id, row["name"]))
    return dict(row) if row else None


async def names(pool, tenant_id: str) -> list[str]:
    async with pool.connection() as conn:
        rows = await (await conn.execute("SELECT name, is_default FROM doc_formats WHERE tenant_id = %s ORDER BY name", (tenant_id,))).fetchall()
    return [r["name"] + (" (default)" if r["is_default"] else "") for r in rows]


async def learn(app, ctx, ref: str) -> dict:
    """Run pdf_engine.look on a sample in the sandbox: {'look', 'logo' bytes | None, 'note'} or {'error'}."""
    from src.agent.doc_tools import PDF_ENGINE
    data, _, filename = await actions._fetch(app, ref, ctx)
    name = safe_name(filename or "sample.pdf")
    code = "import sys\nsys.path.insert(0, 'in')\nimport _pdf_engine as pe\nRESULT = pe.main('in/_spec.json')\n"
    spec = {"op": "look", "inputs": [f"in/{name}"], "args": {}}
    res = await app.state.sandbox.run(code, {name: data, "_pdf_engine.py": PDF_ENGINE,
                                             "_spec.json": json.dumps(spec).encode()}, timeout_s=60)
    out = res.get("result")
    if not isinstance(out, dict):
        return {"error": "the sample could not be read: " + (res.get("error") or res.get("stderr") or "")[-200:]}
    if out.get("error"):
        return out
    logo = app.state.sandbox.read_output(res["job_id"], "logo.png") if out.get("logo") and res.get("job_id") else None
    return {"look": out.get("look") or {}, "logo": logo, "note": out.get("note")}


async def doc_format(app, ctx, args: dict) -> dict:
    """save | list | delete. save takes style, look, logo_ref and sample_ref (a PDF or photo they like: its colour, font,
    letterhead and logo are read from it; what they said wins over what was read)."""
    action = args.get("action") or "save"
    pool = app.state.pool
    if action == "list":
        async with pool.connection() as conn:
            rows = await (await conn.execute(
                "SELECT name, look, is_default, logo IS NOT NULL AS has_logo, uses FROM doc_formats WHERE tenant_id = %s ORDER BY name",
                (ctx.tenant_id,))).fetchall()
        return {"formats": [dict(r) for r in rows], "count": len(rows)}
    name = name_of(args.get("name"))
    if not NAME_RE.fullmatch(name or ""):
        return {"error": "give the format a short name, like 'my-letterhead' or 'school-timetable'"}
    if action == "delete":
        async with pool.connection() as conn:
            cur = await conn.execute("DELETE FROM doc_formats WHERE tenant_id = %s AND name = %s", (ctx.tenant_id, name))
        return {"deleted": cur.rowcount > 0, "name": name}
    if action != "save":
        return {"error": "action must be save, list or delete"}
    look, dropped = clean_look(args.get("look"), args.get("style"))
    logo = logo_name = None
    learned = {}
    if args.get("sample_ref"):
        got = await learn(app, ctx, str(args["sample_ref"]))
        if got.get("error"):
            return got
        learned = {k: v for k, v in clean_look(got["look"])[0].items() if k not in look}
        look = {**learned, **look}
        if got.get("logo"):
            logo, logo_name = got["logo"], "logo.png"
    if args.get("logo_ref"):
        data, _, filename = await actions._fetch(app, str(args["logo_ref"]), ctx)
        if not picture_kind(data):
            return {"error": "the logo must be a picture (PNG, JPG, GIF or WebP); a PDF logo can be given as sample_ref instead"}
        if len(data) > MAX_LOGO:
            return {"error": "the logo is larger than 1 MB; ask for a smaller picture"}
        logo, logo_name = data, safe_name(filename or "logo.png")
    look.pop("logo", None)
    if not look and logo is None:
        return {"error": "nothing to save: give style, look (accent, font, landscape, page, letterhead, line, footer, border), a logo_ref or a sample_ref"}
    async with pool.connection() as conn:
        have = await (await conn.execute("SELECT name, is_default FROM doc_formats WHERE tenant_id = %s", (ctx.tenant_id,))).fetchall()
        if name not in {r["name"] for r in have} and len(have) >= MAX_FORMATS:
            return {"error": f"{MAX_FORMATS} formats are saved already; delete one first"}
        default = bool(args.get("default")) or not have or (len(have) == 1 and have[0]["name"] == name and have[0]["is_default"])
        async with conn.transaction():
            if default:
                await conn.execute("UPDATE doc_formats SET is_default = false WHERE tenant_id = %s AND name <> %s", (ctx.tenant_id, name))
            await conn.execute(
                """INSERT INTO doc_formats (tenant_id, name, look, logo, logo_name, is_default) VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (tenant_id, name) DO UPDATE SET look = EXCLUDED.look,
                        logo = COALESCE(EXCLUDED.logo, doc_formats.logo), logo_name = COALESCE(EXCLUDED.logo_name, doc_formats.logo_name),
                        is_default = EXCLUDED.is_default OR doc_formats.is_default, updated_at = now()""",
                (ctx.tenant_id, name, json.dumps(look), logo, logo_name, default))
    out = {"saved": True, "name": name, "look": look, "logo": bool(logo) or None, "default": default,
           "next": ("Tell them in one line what the format is and that documents will now be made this way"
                    + (" by default" if default else f" when they ask for '{name}'") + ". They can ask to see, change or remove their formats any time.")}
    if learned:
        out["read_from_sample"] = learned
        out["next"] += " Say what was taken from their sample (colour, font, letterhead, logo) so they can correct it."
    if dropped:
        out["not_saved"] = dropped
    return out
