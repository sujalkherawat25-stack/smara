"""Web search for the agent.

Runs the search API when one is set up, then Smara's own cloud browser. Read-only, so it runs without a
tap; it returns a short list the agent can then open with browser_step. Through Tavily the list also carries the text of the
top pages, so most facts need no browser at all.
"""
import base64
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from src.agent.policy import SessionCtx


ENGINES = (
    ("duckduckgo", "https://html.duckduckgo.com/html/?q={q}"),
    ("bing", "https://www.bing.com/search?q={q}"),
)
SKIP_HOSTS = ("duckduckgo.com", "bing.com", "microsoft.com", "msn.com", "go.microsoft.com", "r.bing.com")
MAX_RESULTS = 8
# Seen live, 20-27 Dec 2026: 3 in 4 replies that took over 3 minutes were web look-ups that opened page after page in the
# browser for a fact the search itself could have carried. Tavily returns each result's page text in the same call (same credit).
TEXT_RESULTS, PAGE_TEXT_CHARS = 4, 2500
WITH_TEXT = ("The text of the top pages is in each result's `text`: answer from it and name the page it came from. Open a page "
             "with browser_step only for what is not there (a form to fill, a list that loads later, a page the text cut off).")


def real_url(href: str) -> str:
    """Search engines wrap result links in redirects; return the destination."""
    u = urlparse(href if "://" in href else "https:" + href if href.startswith("//") else href)
    q = parse_qs(u.query)
    if (u.hostname or "").endswith("bing.com") and q.get("u"):
        # Bing: u = "a1" + urlsafe base64 of the destination
        raw = q["u"][0]
        if raw.startswith("a1"):
            try:
                target = base64.urlsafe_b64decode(raw[2:] + "=" * (-len(raw[2:]) % 4)).decode("utf-8", "replace")
                if target.startswith("http"):
                    return target
            except ValueError:
                pass
    for key in ("uddg", "u", "url"):
        if key in q and q[key]:
            target = unquote(q[key][0])
            if target.startswith("http"):
                return target
    return href


def parse_results(elements: list[dict]) -> list[dict]:
    """Group links by destination: the first text is the title, a longer later one is the snippet."""
    seen: dict[str, dict] = {}
    for e in elements:
        if e.get("tag") != "a" or not e.get("href"):
            continue
        url = real_url(e["href"])
        host = (urlparse(url).hostname or "").lower()
        if not url.startswith("http") or any(host == h or host.endswith("." + h) for h in SKIP_HOSTS):
            continue
        text = " ".join((e.get("text") or "").split())
        if not text:
            continue
        hit = seen.setdefault(url, {"title": text, "url": url, "snippet": ""})
        if text != hit["title"] and len(text) > len(hit["snippet"]):
            hit["snippet"] = text[:300]
    return list(seen.values())[:MAX_RESULTS]


async def api_search(key: str, query: str, client=None) -> list[dict]:
    """Brave Search API: reliable from a server (no bot checks). Used first when BRAVE_SEARCH_API_KEY is set."""
    import httpx
    http = client or httpx.AsyncClient(timeout=15)
    try:
        r = await http.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": MAX_RESULTS, "country": "in"},
                           headers={"X-Subscription-Token": key, "Accept": "application/json"})
        r.raise_for_status()
        rows = (r.json().get("web") or {}).get("results") or []
    finally:
        if client is None:
            await http.aclose()
    return [{"title": x.get("title", "")[:150], "url": x.get("url", ""), "snippet": (x.get("description") or "")[:300]}
            for x in rows if x.get("url", "").startswith("http")][:MAX_RESULTS]


async def tavily_search(key: str, query: str, client=None) -> list[dict]:
    """Tavily search API: made for AI agents, reliable from a server. Used first when TAVILY_API_KEY is set."""
    import httpx
    http = client or httpx.AsyncClient(timeout=15)
    try:
        r = await http.post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {key}"},
                            json={"query": query, "max_results": MAX_RESULTS, "search_depth": "basic", "country": "india",
                                  "include_raw_content": "markdown"})
        r.raise_for_status()
        rows = r.json().get("results") or []
    finally:
        if client is None:
            await http.aclose()
    out = [{"title": (x.get("title") or "")[:150], "url": x.get("url", ""), "snippet": (x.get("content") or "")[:300],
            "raw": " ".join(str(x.get("raw_content") or "").split())}
           for x in rows if (x.get("url") or "").startswith("http")][:MAX_RESULTS]
    for i, row in enumerate(out):        # the text of the top pages comes with the search: a fact needs no browser trip
        raw = row.pop("raw")
        if i < TEXT_RESULTS and len(raw) >= 200:
            row["text"] = raw[:PAGE_TEXT_CHARS] + ("…" if len(raw) > PAGE_TEXT_CHARS else "")
    return out


async def tavily_extract(key: str, url: str, client=None) -> str:
    """The text of one public page (or PDF), fetched by Tavily's own servers, not Smara's browser."""
    import httpx
    http = client or httpx.AsyncClient(timeout=30)
    try:
        r = await http.post("https://api.tavily.com/extract", headers={"Authorization": f"Bearer {key}"},
                            json={"urls": [url], "extract_depth": "advanced"})
        r.raise_for_status()
        rows = r.json().get("results") or []
    finally:
        if client is None:
            await http.aclose()
    return str((rows[0] if rows else {}).get("raw_content") or "").strip()


READ_ANYWAY_CHARS = 12000


def needs_reading(args: dict, out: dict) -> bool:
    """The browser went to a public page and got nothing to read: the site turned it away, or a PDF showed no text."""
    if not isinstance(out, dict) or not isinstance(args, dict) or args.get("action") != "navigate" or not args.get("url"):
        return False
    from src.agent.browse import refused
    if refused(out) or "denied" in str(out.get("title") or "").lower():
        return True
    url = str(out.get("url") or args["url"]).lower().split("?")[0]
    return url.endswith(".pdf") and len(str(out.get("text") or "").strip()) < 200


async def read_anyway(app, args: dict, out: dict) -> dict:
    """15 Dec 2026: SBI Card and Zomato turned the cloud browser away, and a BMTC fare chart (a PDF) opened with no text, so a
    fare was quoted from a copy site and was wrong. A public page the browser could not read is read through Tavily instead
    (read-only: no clicking, no sign-in). Nothing is sent but the address."""
    key = getattr(getattr(app.state, "settings", None), "tavily_api_key", "")
    if not key or not needs_reading(args, out):
        return out
    url = str(args["url"])
    try:
        text = await tavily_extract(key, url)
    except Exception as e:
        return {**out, "read_anyway": f"could not read it another way either ({type(e).__name__})"}
    if len(text) < 80:
        return out
    return {"url": url, "title": out.get("title") or "", "text": text[:READ_ANYWAY_CHARS], "via": "reader",
            "note": "Smara's browser could not read this page (the site turned it away, or it was a PDF), so this is its text "
                    "read another way. It is read-only: you cannot click or sign in here. Quote it as what the page says."}


async def web_search(app, ctx: SessionCtx, args: dict) -> dict:
    query = " ".join(str(args.get("query", "")).split())[:300]
    if len(query) < 2:
        return {"error": "query is too short"}
    browsers, sid, last_error = app.state.browsers, f"{ctx.id}:search", ""
    tavily = getattr(app.state.settings, "tavily_api_key", "")
    if tavily:                       # the first choice: made for agents; a failure or an empty answer falls through to Brave
        try:
            if results := await tavily_search(tavily, query):
                return {"query": query, "engine": "tavily-api", "via": "api", "results": results,
                        "next": WITH_TEXT if any("text" in r for r in results) else
                                "open a result with browser_step navigate, then read it"}
        except Exception as e:
            last_error = f"tavily failed: {type(e).__name__}"
    key = getattr(app.state.settings, "brave_search_api_key", "")
    if key:                          # the search API first: reliable from a server, no browser needed
        try:
            if results := await api_search(key, query):
                return {"query": query, "engine": "brave-api", "via": "api", "results": results,
                        "next": "open a result with browser_step navigate, then read it"}
        except Exception as e:
            last_error = f"search api failed: {type(e).__name__}"
    # Smara's own cloud browser (the search API above is tried first).
    try:
        for name, template in ENGINES:
            step = {"action": "navigate", "url": template.format(q=quote_plus(query)), "links": True}
            out = await browsers.step(sid, step, tenant_id=ctx.tenant_id)
            if out.get("error"):
                last_error = out["error"]
                await browsers.close(sid)
                continue
            results = parse_results(out.get("links") or [])
            if results:
                return {"query": query, "engine": name, "via": "server", "results": results,
                        "next": "open a result with browser_step navigate, then read it"}
            last_error = f"{name} returned no results (possibly a bot check)"
            await browsers.close(sid)
    finally:
        await browsers.close(sid)
    return {"error": f"search did not work: {last_error[:200]}.",
            "next": "Smara's cloud browser could not read search results just now. Try other words, or open a site you know "
                    "directly with browser_step navigate."}
