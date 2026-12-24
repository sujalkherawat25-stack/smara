"""Long-lived browser for one agent session: one JSON command per stdin line,
one JSON result per stdout line. The page persists between steps, so the agent
can observe -> act -> observe. Same SSRF guard as the one-shot tools.

It runs the very same engine as the owner's PC helper (bridge/smara_bridge.py):
numbered refs for every control, actions by ref, and a report of what each step
changed. One way of seeing and acting, wherever the browser is.

    {"action": "navigate", "url": "https://..."} | {"action": "read"} | {"action": "text"}
    {"action": "click", "ref": 12} | {"action": "fill", "ref": 7, "value": "..."} | {"action": "press", "value": "Enter"}

With --state, the first stdin line is the person's saved sign-ins ({"cookies": [...], "origins": [...]}), loaded into a fresh
browser. The sign-in page (src/box/signin_link.py) drives the same browser with the person_* actions below: a picture of the
page, a tap, typing, a key, scrolling. What the person types is never echoed back, and the agent never gets these actions.
"""
import asyncio
import base64
import json
import re
import sys
from pathlib import Path

from src.box.click_guard import ClickGuard
from src.box.guard import check_url
from src.box.tools import browser_page

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bridge"))
import smara_bridge as engine  # noqa: E402  (the shared browser engine)

PHONE = {"width": 390, "height": 760}            # the page as a phone shows it, while the person is signing in
DESK = {"width": 1366, "height": 900}
KEYS = {"Enter", "Backspace", "Tab", "Escape", "ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Space"}


def site_pattern(site: str):
    return re.compile(r"(^|\.)" + re.escape(site.lstrip(".").lower()) + r"$")


async def _banner(page, shown: bool) -> None:
    """Hide Smara's own "working on this page / Stop" bar while the person drives: it would cover the site's page and their
    taps. Shown again when they hand the browser back."""
    try:
        await page.evaluate("s => { const b = document.getElementById('smara-agent-banner'); if (b) b.style.display = s ? '' : 'none'; }",
                            shown)
    except Exception:
        pass


async def person(page, cmd: dict) -> dict:
    """The person's own hands on the page (the sign-in page). Returns no text from the page: only a picture goes back."""
    action = cmd["action"]
    page = engine.current(page)                                   # a site that opened its sign-in in a new tab: that tab
    if action == "person_view":
        size = PHONE if cmd.get("phone") else DESK
        if page.viewport_size != size:
            await page.set_viewport_size(size)
        await _banner(page, shown=not cmd.get("phone"))
        return {"ok": True}
    await _banner(page, shown=False)                              # Smara's "working on this page" bar is not the person's
    if action == "person_shot":
        shot = await page.screenshot(type="jpeg", quality=60, timeout=10000)
        return {"jpeg": base64.b64encode(shot).decode(), "url": page.url, "size": page.viewport_size}
    if action == "person_tap":
        size = page.viewport_size or DESK
        x, y = float(cmd.get("x", 0)), float(cmd.get("y", 0))
        if not (0 <= x <= 1 and 0 <= y <= 1):
            return {"error": "tap outside the page"}
        await page.mouse.click(x * size["width"], y * size["height"])
        return {"ok": True}
    if action == "person_type":
        await page.keyboard.type(str(cmd.get("text", ""))[:500], delay=20)
        return {"ok": True}                                       # never what was typed
    if action == "person_key":
        key = str(cmd.get("value", ""))
        if key not in KEYS:
            return {"error": "that key is not offered"}
        await page.keyboard.press(" " if key == "Space" else key)
        return {"ok": True}
    if action == "person_scroll":
        await page.mouse.wheel(0, max(-2000, min(2000, int(cmd.get("dy", 0)))))
        return {"ok": True}
    return {"error": "unknown action"}


async def handle(page, cmd: dict, guard: ClickGuard | None = None) -> dict:
    if guard is None:
        return await _handle(page, cmd)
    guard.begin(cmd, engine.current(page).url)
    out = await _handle(page, cmd)
    if guard.stopped and isinstance(out, dict):
        out["stopped_before_sending"], guard.stopped = guard.stopped, None
    return out


async def _handle(page, cmd: dict) -> dict:
    action = cmd.get("action")
    if str(action).startswith("person_"):
        return await person(page, cmd)
    if action == "saved_state":                    # cookies and site storage, to be encrypted by the app (never shown to the agent)
        return {"state": await page.context.storage_state()}
    if action == "forget_site":                    # signed out: that site's cookies go from this browser at once
        site = str(cmd.get("site", "")).strip().lower()
        if not site:
            return {"error": "no site"}
        await page.context.clear_cookies(domain=site_pattern(site))
        await page.context.add_init_script(
            "if (new RegExp(%s).test(location.hostname)) { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }"
            % json.dumps(site_pattern(site).pattern))
        return {"ok": True}
    if action == "navigate":
        await check_url(str(cmd.get("url", "")))          # resolves the host: nothing private, ever
    return await engine.handle(page, cmd, allow_private=False)


async def main() -> None:
    loop = asyncio.get_running_loop()
    tenant = sys.argv[sys.argv.index("--tenant") + 1] if "--tenant" in sys.argv[:-1] else None
    state = None
    if "--state" in sys.argv:
        state = json.loads(await loop.run_in_executor(None, sys.stdin.readline) or "{}")
    guard = ClickGuard(engine.request_effect, (state or {}).get("sites") or ())
    async with browser_page(tenant_id=tenant, storage_state=state, allows=guard.allows) as page:
        print(json.dumps({"ready": True}), flush=True)
        while line := await loop.run_in_executor(None, sys.stdin.readline):
            try:
                out = await handle(page, json.loads(line), guard)
            except Exception as e:
                out = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
            print(json.dumps(out, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
