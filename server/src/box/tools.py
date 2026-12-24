"""Playwright tools. Run only inside the worker subprocess (see client.py)."""
import os
import re
import select
import shutil
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from playwright.async_api import async_playwright

from src.box.egress_proxy import EgressProxy
from src.box.guard import check_url, resolves_private, validate_plan

# Only for the headless fallback, which would otherwise announce "HeadlessChrome". A real headed browser keeps its own.
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"
VIEWPORT = {"width": 1366, "height": 900}
LOCALE, TIMEZONE = "en-IN", "Asia/Kolkata"          # the shops are in India; a US/UTC browser on an Indian site stands out
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
TEXT_CAP = 1500

# Smallest containers that look like a supplier card (selectors on IndiaMART are
# unstable, so this keys off the visible "Contact Supplier" button text).
CARD_JS = """() => {
  const hits = [...document.querySelectorAll('div,li,article')].filter(e => {
    const t = e.innerText || '';
    return t.length > 30 && t.length < 700 && /contact supplier/i.test(t);
  });
  return hits.filter(e => !hits.some(o => o !== e && e.contains(o))).map(e => e.innerText);
}"""
_PRICE = re.compile(r"₹\s?[\d,]+(?:\.\d+)?(?:\s*/\s*[A-Za-z]+)?")


def start_virtual_display() -> subprocess.Popen | None:
    """A virtual screen (Xvfb) so the server runs a normal, headed browser instead of a headless one. None when there is
    already a display, or Xvfb is not installed (then the browser falls back to headless)."""
    if os.environ.get("DISPLAY") or not shutil.which("Xvfb"):
        return None
    # Xvfb picks a free screen number itself and writes it to the pipe once it is ready (-displayfd). A number made from the
    # process id could land on a screen another worker still held, and then the browser silently ran headless.
    read_end, write_end = os.pipe()
    try:
        proc = subprocess.Popen(["Xvfb", "-displayfd", str(write_end), "-screen", "0", "1366x900x24", "-nolisten", "tcp"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, pass_fds=(write_end,))
    finally:
        os.close(write_end)
    number = ""
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not number.endswith("\n") and proc.poll() is None:
            if select.select([read_end], [], [], 0.2)[0]:
                chunk = os.read(read_end, 16).decode("ascii", "ignore")
                if not chunk:
                    break
                number += chunk
    finally:
        os.close(read_end)
    number = number.strip()
    if proc.poll() is not None or not number.isdigit():
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        return None
    os.environ["DISPLAY"] = f":{number}"
    return proc


def profile_dir(tenant_id: str | None) -> Path | None:
    """Where a shop's browser keeps its cookies between chats (cookie choices, sign-ins the owner completed), like a
    person's own browser. None when profiles are off (BROWSER_PROFILE_ROOT unset) or the id is not a plain id."""
    base = os.environ.get("BROWSER_PROFILE_ROOT", "").strip()
    if not base or not tenant_id or not _SAFE_ID.match(tenant_id):
        return None
    path = Path(base) / tenant_id
    path.mkdir(parents=True, exist_ok=True)
    drop_metrics(path)
    return path


# Chromium leaves a 4 MB usage-statistics file (BrowserMetrics-*.pma) in a kept profile on every start and, with
# reporting off, moves the old ones to DeferredBrowserMetrics, where nothing ever removes them (Dec 2026: gigabytes
# of them piled up). No launch flag stops it (tried), so the files go before each start.
# Nothing a person saved is in these two folders: cookies and sign-ins live in Default/.
METRICS_FOLDERS = ("BrowserMetrics", "DeferredBrowserMetrics")


def drop_metrics(profile: Path) -> int:
    """Remove Chromium's leftover statistics files from a kept profile; returns how many went. Never raises."""
    gone = 0
    for name in METRICS_FOLDERS:
        folder = profile / name
        if folder.is_symlink() or not folder.is_dir():
            continue
        for f in folder.glob("*.pma"):
            try:
                if f.is_file() and not f.is_symlink():
                    f.unlink()
                    gone += 1
            except OSError:
                pass
    return gone


def launch_options(headless: bool, proxy: dict | None = None) -> dict:
    # The plain automation marks a simple bot check reads (navigator.webdriver, the "controlled by automated software" switch) are
    # left off; nothing else about the browser is faked.
    opts = {"headless": headless, "args": ["--lang=en-IN", "--window-size=1366,900", "--disable-blink-features=AutomationControlled"],
            "ignore_default_args": ["--enable-automation"]}
    if proxy:                                          # every request leaves through the egress proxy; WebRTC may not go around it
        opts["proxy"] = proxy
        opts["args"] += ["--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]
    return opts


def context_options(headless: bool) -> dict:
    # A page's background worker could send around the request checks below, so none is started.
    opts = {"viewport": VIEWPORT, "locale": LOCALE, "timezone_id": TIMEZONE, "service_workers": "block"}
    if headless:
        opts["user_agent"] = UA                        # headless only: do not announce HeadlessChrome
    return opts


async def hold_back(route) -> None:
    """Stop a request and leave the page as it is, so the same click still works once the owner says yes. Refused in any other way, a
    form takes the browser to an error page; "aborted" is what the browser reports when a page load is simply cancelled."""
    await route.abort("aborted")


@asynccontextmanager
async def browser_page(tenant_id: str | None = None, storage_state: dict | None = None, allows=None):
    """`allows(request)`: a second say on each request (click_guard.ClickGuard)."""
    # BROWSER_CDP_URL points the server at a hosted remote browser (a provider's real browsers and network). The same
    # SSRF route guard applies either way. Empty = run Chromium on this server: headed on a virtual screen when Xvfb is
    # installed, with the shop's own persistent profile when BROWSER_PROFILE_ROOT is set; else headless and fresh.
    cdp = os.environ.get("BROWSER_CDP_URL", "").strip()
    display = None if cdp else start_virtual_display()
    headless = not cdp and not os.environ.get("DISPLAY")
    browser = ctx = None
    egress = None if cdp else EgressProxy()            # Chromium on this server reaches public addresses only
    try:
        if egress is not None:
            await egress.__aenter__()
        proxy = egress.chromium if egress is not None else None
        async with async_playwright() as p:
            if cdp:
                browser = await p.chromium.connect_over_cdp(cdp)
                ctx = await browser.new_context(viewport=VIEWPORT, locale=LOCALE, timezone_id=TIMEZONE)
            else:
                # With saved sign-ins (storage_state given, encrypted in the vault), nothing of the person's is kept on disk:
                # a fresh browser starts from what was saved. The plain profile folder is only used without them.
                profile = profile_dir(tenant_id) if storage_state is None else None
                if profile is not None:
                    try:                               # one browser per profile at a time; a second chat gets a fresh one
                        ctx = await p.chromium.launch_persistent_context(str(profile), **launch_options(headless, proxy), **context_options(headless))
                    except Exception:
                        ctx = None
                if ctx is None:
                    browser = await p.chromium.launch(**launch_options(headless, proxy))
                    state = {"cookies": list(storage_state.get("cookies") or []), "origins": list(storage_state.get("origins") or [])} \
                        if storage_state else None
                    ctx = await browser.new_context(**context_options(headless), **({"storage_state": state} if state else {}))

            async def guard(route):  # a second check on what the page asks for (redirect hops only the egress proxy sees)
                if await resolves_private(urlparse(route.request.url).hostname or ""):
                    await route.abort()
                elif allows is not None and not allows(route.request):
                    await hold_back(route)
                else:
                    await route.continue_()

            await ctx.route("**/*", guard)
            page = await ctx.new_page()
            page.set_default_timeout(15000)
            try:
                yield page
            finally:
                if browser is not None:
                    await browser.close()
                else:
                    await ctx.close()
    finally:
        if egress is not None:
            await egress.__aexit__()
        if display is not None:
            display.kill()
            display.wait()


def parse_card(text: str) -> dict | None:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    skip = {"contact supplier", "get best price", "call", "send enquiry", "verified"}
    body = [l for l in lines if l.lower() not in skip]
    if not body:
        return None
    price = next(iter(_PRICE.findall(text)), None)
    rest = [l for l in body[1:] if not _PRICE.search(l)]
    return {"title": body[0][:120], "price": price,
            "location": next((l for l in rest if len(l) <= 40), None)}


def parse_cards(texts: list[str], limit: int) -> list[dict]:
    seen, out = set(), []
    for t in texts:
        card = parse_card(t)
        if card and card["title"].lower() not in seen:
            seen.add(card["title"].lower())
            out.append(card)
    return out[:limit]


async def scrape_indiamart_quotes(product: str, limit: int = 10) -> dict:
    """Read-only public search. Heuristic extraction; not validated on the live site."""
    url = f"https://dir.indiamart.com/search.mp?ss={quote_plus(product.strip()[:80])}"
    async with browser_page() as page:
        await page.goto(url, wait_until="domcontentloaded")
        try:
            await page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        quotes = parse_cards(await page.evaluate(CARD_JS), min(limit, 20))
    return {"product": product, "source": url, "quotes": quotes}


async def run_personal_browser_task(plan: list[dict]) -> dict:
    """Execute an owner-approved plan. Caller must have obtained approval."""
    plan = validate_plan(plan)
    extracted: list[str] = []
    async with browser_page() as page:
        for step in plan:
            a = step["action"]
            if a == "goto":
                await check_url(step["url"])
                await page.goto(step["url"], wait_until="domcontentloaded")
            elif a == "click":
                await page.click(step["selector"])
            elif a == "fill":
                await page.fill(step["selector"], str(step.get("value", "")))
            elif a == "press":
                await page.keyboard.press(str(step.get("value", "Enter")))
            elif a == "wait":
                await page.wait_for_timeout(min(int(step.get("value", 1000)), 5000))
            elif a == "extract_text":
                extracted.append((await page.inner_text(step["selector"]))[:TEXT_CAP])
        return {"url": page.url, "title": await page.title(), "extracted": extracted}
