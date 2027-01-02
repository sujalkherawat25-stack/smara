"""The live picture of Smara's own browser for the app's Browser pane, and the owner's own hands in it.

The browser helper answers the app on this PC only (127.0.0.1, a fresh token per browser, kept in the browser's control file, which the
app's native side reads and the page in the window never sees). Frames come from Chromium's own screencast, only while the pane is open;
they stay in memory, are never written to disk and never reach the model. The owner's clicks and keys are accepted only after they pressed
Take control, which pauses Smara exactly as a sign-in hand-over does. What they type is passed to the page and kept nowhere."""
from __future__ import annotations

import asyncio
import hmac
import json
import secrets
import time

PACE_S = .05          # between frames: about 20 a second at most
WATCH_S = 4            # no look for this long: the pane is closed, stop the picture
WAIT_S = .4            # a look waits this long for the next frame
MAX_LINE = 64 * 1024
MAX_EVENTS = 60
FRAME = {"format": "jpeg", "quality": 65, "maxWidth": 1280, "maxHeight": 1000, "everyNthFrame": 1}
KEYS = {"Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown",
        "Shift+Tab", "Control+a", "Control+c", "Control+x", "Control+z"}


class LiveView:
    def __init__(self, browser):
        self.browser = browser                 # NativeBrowser: its engine, session and control
        self.token = secrets.token_hex(24)
        self.server = None
        self.cdp = self.page = self.keeper = None
        self.frame, self.size, self.seq = "", (1, 1), 0
        self.fresh = asyncio.Event()
        self.looked = 0.0
        self.lock, self.hands = asyncio.Lock(), asyncio.Lock()

    def start(self) -> None:
        """Called from the helper's own thread; the server lives on the browser's loop."""
        if self.server is None:
            port = self.browser.engine._call(self._listen(), 10)
            self.browser.control.update(live={"port": port, "token": self.token})

    def close(self) -> None:
        """Before the browser closes: no picture, no open port."""
        async def end():
            self.looked = 0.0
            await self.stop_picture()
            if self.server is not None:
                self.server.close()
        try:
            self.browser.engine._call(end(), 5)
            self.browser.control.update(live=None)
        except Exception:  # noqa: BLE001 - the browser is going away with it
            pass

    async def _listen(self) -> int:
        self.server = await asyncio.start_server(self._answer, "127.0.0.1", 0, limit=MAX_LINE)
        return self.server.sockets[0].getsockname()[1]

    async def _answer(self, reader, writer) -> None:
        try:
            request = json.loads(await asyncio.wait_for(reader.readline(), 5))
            if not isinstance(request, dict) or not hmac.compare_digest(str(request.get("token") or "").encode(), self.token.encode()):
                return                         # not the app: say nothing
            try:
                reply = await self.handle(request)
            except Exception as error:  # noqa: BLE001 - a page that went away mid-click is not a crash; no typed text in the message
                reply = {"error": str(error)[:200] if isinstance(error, ValueError) else f"The page did not take that ({type(error).__name__})"}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        except Exception:  # noqa: BLE001
            pass
        finally:
            writer.close()

    def current(self):
        session = self.browser.engine.sessions.get(self.browser.session)
        page = session.pages.get(session.active_tab) if session and session.active_tab else None
        return None if page is None or page.is_closed() else page

    def paused(self) -> bool:
        return bool(self.browser.control.state().get("paused"))

    async def handle(self, request: dict) -> dict:
        what = request.get("do")
        if what == "look":
            return await self.look(int(request.get("since") or 0))
        if what == "take":
            self.browser.latest = None         # what Smara saw before is out of date once the owner has used the page
            self.browser.control.update(paused=True)
            return {"paused": True}
        if what == "give_back":
            self.browser.latest = None
            self.browser.control.update(paused=False)
            return {"paused": False}
        if what == "input":
            if not self.paused():
                raise ValueError("Press Take control first")
            async with self.hands:             # in the order the owner did them
                for event in (request.get("events") or [])[:MAX_EVENTS]:
                    await self.do(event)
            return {"done": True}
        raise ValueError("Unknown request")

    async def look(self, since: int) -> dict:
        self.looked = time.monotonic()
        page = self.current()
        if page is None:
            await self.stop_picture()
            return {"seq": 0, "url": "", "title": "", "paused": self.paused(), "open": False}
        await self.picture_of(page)
        if self.seq <= since:
            self.fresh.clear()
            try:
                await asyncio.wait_for(self.fresh.wait(), WAIT_S)
            except asyncio.TimeoutError:
                pass
        try:
            title = await asyncio.wait_for(page.title(), 1)
        except Exception:  # noqa: BLE001 - it is loading
            title = ""
        out = {"seq": self.seq, "url": page.url[:500], "title": title[:200], "paused": self.paused(), "open": True}
        return {**out, "frame": self.frame, "width": self.size[0], "height": self.size[1]} if self.seq > since and self.frame else out

    async def picture_of(self, page) -> None:
        async with self.lock:
            if self.page is page and self.cdp is not None:
                return
            await self._stop()
            cdp = await page.context.new_cdp_session(page)

            whole, again = page.viewport_size or {}, [2]      # no fixed size in a real window: every picture is the whole page there

            def came(event):
                if self.cdp is cdp:
                    meta = event.get("metadata") or {}
                    size = (meta.get("deviceWidth") or 1, meta.get("deviceHeight") or 1)
                    # A hidden browser's first picture can be cut to its starting window, without the bottom fifth of the page, and a
                    # page that does not move sends no second one (2 Jan 2027). Put the size right instead of showing it.
                    if whole and again[0] and (size[0] < whole["width"] - 1 or size[1] < whole["height"] - 1):
                        again[0] -= 1
                        asyncio.ensure_future(self._whole(page, whole))
                        return
                    self.frame, self.seq, self.size = event["data"], self.seq + 1, size
                    self.fresh.set()
                asyncio.ensure_future(self._ack(cdp, event["sessionId"]))
            cdp.on("Page.screencastFrame", came)
            self.cdp, self.page, self.frame = cdp, page, ""
            await cdp.send("Page.startScreencast", FRAME)
            if self.keeper is None or self.keeper.done():
                self.keeper = asyncio.ensure_future(self._keep())

    @staticmethod
    async def _ack(cdp, ident) -> None:
        await asyncio.sleep(PACE_S)            # the next frame comes only after this one is answered
        try:
            await cdp.send("Page.screencastFrameAck", {"sessionId": ident})
        except Exception:  # noqa: BLE001 - the tab closed
            pass

    @staticmethod
    async def _whole(page, size: dict) -> None:
        try:                                   # only a change of size makes the hidden window grow to the page's own
            await page.set_viewport_size({**size, "height": size["height"] + 1})
            await page.set_viewport_size(size)
        except Exception:  # noqa: BLE001 - the tab closed
            pass

    async def _keep(self) -> None:
        while self.cdp is not None:
            await asyncio.sleep(1)
            if time.monotonic() - self.looked > WATCH_S:
                await self.stop_picture()

    async def stop_picture(self) -> None:
        async with self.lock:
            await self._stop()

    async def _stop(self) -> None:
        cdp, self.cdp, self.page, self.frame = self.cdp, None, None, ""
        if cdp is not None:
            try:
                await asyncio.wait_for(cdp.detach(), 2)        # ends the screencast too
            except Exception:  # noqa: BLE001
                pass

    async def do(self, event: dict) -> None:
        """One thing the owner did in the pane. Positions are 0 to 1 across the picture they saw."""
        page, kind = self.current(), event.get("kind")
        if page is None:
            raise ValueError("No page is open")
        if kind in ("click", "wheel"):
            x, y = (min(1.0, max(0.0, float(event.get(k) or 0))) * size for k, size in zip(("x", "y"), self.size))
            if kind == "click":
                await page.mouse.click(x, y, click_count=2 if event.get("double") else 1)
            else:
                await page.mouse.move(x, y)
                await page.mouse.wheel(0, max(-2000.0, min(2000.0, float(event.get("dy") or 0))))
        elif kind == "text":
            text = str(event.get("text") or "")[:4000]
            await (page.keyboard.type(text) if len(text) <= 3 else page.keyboard.insert_text(text))
        elif kind == "key" and event.get("key") in KEYS:
            await page.keyboard.press(event["key"])
        elif kind == "back":
            await page.go_back(wait_until="commit", timeout=8000)
        elif kind == "reload":
            await page.reload(wait_until="commit", timeout=8000)
        else:
            raise ValueError("Unknown input")
