"""What a step in Smara's cloud browser may send, decided by the request and not by the button's words.

A click only commits the person to something if the site knows who they are, or has been given something of theirs. So in a browser
with no sign-in where only searches were typed, every click is free. Once the site has a sign-in, or details were typed, a step the
owner has not approved may not send a change: the request is stopped before it leaves, and the owner is asked (agent_loop).

`leave` comes from the app with each step (policy.step_leave): "all" (the owner approved it), "look" or "ask".
"""
from __future__ import annotations

import re
from urllib.parse import unquote_plus, urlparse

from src.box.saved_sites import site_of

# A read that a site makes through POST names itself so in its address; so does putting something in a basket, which buys nothing.
READS = re.compile(r"search|suggest|autocomplete|typeahead|filter|listing|lookup|availab|serviceab|fares?(?![a-z])|price|quote(?![a-z])|recommend|"
                   r"(?<![a-z])(?:get|list|fetch|load|view|cart|basket|wishlist|captcha|consent)(?![a-z])", re.I)
COMMITS = re.compile(r"order|pay(?![a-z])|payment|checkout|purchase|buy|book(?![a-z])|booking|confirm|submit|delete|send|publish|transfer", re.I)
ACTS = ("click", "press", "fill", "select", "hover")


class ClickGuard:
    def __init__(self, effect, signed_in=()):
        self.effect = effect                     # smara_bridge.request_effect
        self.knows = set(signed_in)              # sites that know the person: signed in, or given something of theirs in this browser
        self.typed: list[str] = []               # what the agent typed that is not a search
        self.habits: set[tuple] = set()          # what pages send by themselves, seen while one was opened by its address
        self.opening = False
        self.leave = "all"
        self.new_page = False                    # the step moved on to another page: what that page loads is not the click's doing
        self.site = ""
        self.stopped: dict | None = None

    def begin(self, cmd: dict, page_url: str) -> None:
        action, self.stopped = str(cmd.get("action", "")), None
        self.site, self.opening = site_of(page_url), action == "navigate"
        if action.startswith("person_"):         # the person's own hands: whatever they do here, the site now knows them
            self.leave = "all"
            if action in ("person_type", "person_key") and self.site:
                self.knows.add(self.site)
        elif action == "navigate":
            self.leave = "all"
            if site_of(str(cmd.get("url", ""))) != self.site:
                self.typed = []
        elif action in ACTS:
            self.leave, self.new_page = cmd.get("leave") or "ask", False
            text = " ".join(str(cmd.get("value") or "").split())
            if action == "fill" and not cmd.get("search") and len(text) >= 2:
                self.typed = [*self.typed, text][-30:]
                if self.site:
                    self.knows.add(self.site)

    def allows(self, request) -> bool:
        """Called for every request of the browser. Never raises: a request that cannot be read is held back."""
        if request.method in ("GET", "HEAD", "OPTIONS"):
            if self.leave != "all" and request.is_navigation_request() and request.frame.parent_frame is None:
                self.new_page = True
            return True
        where = urlparse(request.url)
        habit = (request.method, where.hostname, where.path)
        if self.leave == "all":
            if self.opening and len(self.habits) < 2000:      # not after an approved click: what that sent asks again next time
                self.habits.add(habit)
            return True
        if not (self.typed or self.site in self.knows):
            return True
        try:
            effect = self.effect(method=request.method, url=request.url, kind=request.resource_type, headers=request.headers,
                                 body=request.post_data_buffer or b"", typed=self.typed)
        except Exception:
            effect = "changes"
        if effect == "logging" or self._free(effect, habit, unquote_plus(where.path)):
            return True
        self.stopped = {"site": (where.hostname or "").removeprefix("www."), "what": effect}
        return False

    def _free(self, effect: str, habit: tuple, path: str) -> bool:
        reads = bool(READS.search(path)) and not COMMITS.search(path)
        if effect == "form":                     # old sites search by submitting the whole page
            return reads or (self.leave == "look" and not COMMITS.search(path))
        if effect == "changes":
            return reads
        if self.leave == "look" or reads:
            return True
        return effect == "unknown" and (habit in self.habits or self.new_page)
