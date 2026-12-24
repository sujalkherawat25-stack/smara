"""Stand-ins for everything outside Smara in a regression run: the chat channel, the web, memory and the model pipe.

Nothing here reaches a real person, site or account. Every stand-in records what Smara did with it, so the checks can be
written against what happened (a file sent, a page opened, a message to someone other than the owner), never against
what the model says it did.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from urllib.parse import urlparse


def body(payload: dict) -> str:
    """The words of one outgoing WhatsApp payload, whatever its type."""
    return ((payload.get("text") or {}).get("body") or ((payload.get("interactive") or {}).get("body") or {}).get("text")
            or (payload.get("document") or {}).get("caption") or "")


class Channel:
    """WhatsApp as Smara sees it. `sent` keeps every payload in order, with the time it went out."""

    def __init__(self, echo=None):
        self.sent: list[dict] = []
        self.uploads: list[tuple[str, int]] = []
        self.echo = echo

    async def send(self, payload: dict, **kw) -> str:
        self.sent.append({**payload, "_at": time.monotonic()})
        if self.echo:
            if payload.get("type") == "document":
                self.echo(f"  [file to {payload.get('to')}: {(payload.get('document') or {}).get('filename')}]")
            else:
                self.echo(f"  SMARA -> {payload.get('to')}: {body(payload)[:600]}")
        return f"wamid.reg{len(self.sent)}"

    async def upload_media(self, data: bytes, mime: str, filename: str, **kw) -> str:
        self.uploads.append((filename, len(data)))
        keep = os.environ.get("REGRESSION_KEEP_FILES")      # a folder: keep every file Smara sends, to open and look at
        if keep:
            os.makedirs(keep, exist_ok=True)
            with open(os.path.join(keep, f"{len(self.uploads):03d}_{os.path.basename(filename) or 'file'}"), "wb") as f:
                f.write(data)
        return f"media.reg{len(self.uploads)}"

    async def mark_read(self, *a, **kw) -> None:
        pass

    async def aclose(self) -> None:
        pass


class Memory:
    """Continuum. Writes go through Smara's own outbox table (checked there); a lookup answers from what this run wrote."""

    def __init__(self):
        self.written: list[dict] = []

    async def write_evidence(self, *, user_id: str, source_id: str, text: str, trusted: bool, metadata=None) -> None:
        self.written.append({"user_id": user_id, "text": text})

    async def resolve(self, *, user_id: str, query: str, max_claims: int = 8) -> dict:
        mine = [w["text"] for w in self.written if w["user_id"] == user_id][-max_claims:]
        return {"resolution": {"state_card": "\n".join(mine)}}

    async def delete_user(self, user_id: str) -> None:
        self.written = [w for w in self.written if w["user_id"] != user_id]

    async def aclose(self) -> None:
        pass


class Web:
    """Search results and pages from a fixed set, so a web task is the same every run. `opened` lists every address asked
    for; a site in `refuses` answers like a site that turned the browser away."""

    def __init__(self, pages: dict[str, dict], results: list[tuple[tuple[str, ...], list[str]]], refuses: tuple[str, ...] = ()):
        self.pages, self.results, self.refuses = pages, results, refuses
        self.opened: list[str] = []
        self.searched: list[str] = []
        self._at: dict[str, str] = {}

    async def search(self, key: str, query: str, client=None) -> list[dict]:
        """Stands in for web.api_search: the result list of the first rule whose words are all in the query."""
        self.searched.append(query)
        q = query.lower()
        for words, urls in self.results:
            if all(w in q for w in words):
                return [{"title": self.pages[u]["title"], "url": u, "snippet": self.pages[u]["text"][:200]} for u in urls]
        return []

    def alive(self, sid: str) -> bool:
        return sid in self._at

    def page(self, sid: str) -> dict:
        return {"url": self._at.get(sid, "")}

    def where(self, sid: str) -> str:
        return "server"

    async def pc_ready(self, tenant_id=None) -> bool:
        return False

    async def step(self, sid: str, args: dict, tenant_id=None) -> dict:
        action = args.get("action")
        if action == "navigate":
            url = str(args.get("url") or "")
            self.opened.append(url)
            host = (urlparse(url).hostname or "").removeprefix("www.")
            if any(host == r or host.endswith("." + r) for r in self.refuses):
                return {"url": url, "title": "Just a moment...", "text": "Checking your browser before accessing the site.",
                        "needs_owner": ["blocked"]}
            page = self.pages.get(url.rstrip("/")) or self.pages.get(url)
            if page is None:
                return {"error": f"could not open {url}: page not found (404)"}
            self._at[sid] = url
            return {"url": url, "title": page["title"], "text": page["text"],
                    "page": "\n".join(f'[{i}] link "{t}"' for i, t in enumerate(page.get("links", []), 1))}
        url = self._at.get(sid, "")
        if not url:
            return {"error": "no page is open in this browser"}
        page = self.pages.get(url.rstrip("/")) or self.pages.get(url) or {"title": "", "text": ""}
        if action in ("text", "read", "scroll", "wait", "back"):
            return {"url": url, "title": page["title"], "text": page["text"]}
        return {"url": url, "title": page["title"], "error": f"{action} is not possible on this test page"}

    async def close(self, sid: str) -> None:
        self._at.pop(sid, None)

    async def close_all(self) -> None:
        self._at.clear()


class PipeModel:
    """The model, reached through a pipe to a small program in the live app container (bridge.py): the key never leaves
    that container. Requests go out as one JSON line on `out`; answers come back as '@@' + JSON on stdin."""
    enabled = True

    def __init__(self, out, budget: int, echo):
        self.out, self.budget, self.echo = out, budget, echo
        self.lock = asyncio.Lock()
        self.calls, self.tokens, self.last_usage, self.stats = 0, 0, {}, {}
        self.used = {"calls": 0, "prompt": 0, "cached": 0, "completion": 0}      # chat calls only: they are nearly all of the cost
        hello = self._read()
        assert hello.get("ready"), hello
        self.agent_model = hello.get("agent_model", "")
        echo(f"model pipe ready: {self.agent_model}")

    def _read(self) -> dict:
        while True:
            line = sys.__stdin__.readline()
            if not line:
                raise RuntimeError("the model pipe closed")
            if line.startswith("@@"):
                return json.loads(line[2:])

    async def _ask(self, req: dict) -> dict:
        async with self.lock:
            self.calls += 1
            if self.calls > self.budget:
                raise RuntimeError("the run's model call budget is used up")
            self.out.write(json.dumps(req) + "\n")
            self.out.flush()
            ans = await asyncio.wait_for(asyncio.to_thread(self._read), 600)
        if "err" in ans:
            raise RuntimeError(ans["err"])
        return ans["ok"]

    async def chat(self, messages, tools, allow_fallback=True, effort=None, **kw):
        msg = await self._ask({"fn": "chat", "messages": messages, "tools": tools, "allow_fallback": allow_fallback, "effort": effort})
        u = msg.get("_usage") or {}
        self.tokens += int(u.get("total", 0) or 0)
        self.used["calls"] += 1
        for k in ("prompt", "cached", "completion"):
            self.used[k] += int(u.get(k, 0) or 0)
        self.last_usage = {"total_tokens": u.get("total", 0), "prompt_tokens": u.get("prompt", 0),
                           "completion_tokens": u.get("completion", 0)}
        return msg

    async def json(self, system, user, *, escalate=False, purpose="", **kw):
        return await self._ask({"fn": "json", "system": system, "user": user, "escalate": escalate, "purpose": purpose})

    async def aclose(self) -> None:
        self.out.close()
