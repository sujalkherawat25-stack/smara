"""The web helper behind the `browse` tool: one job on public websites, done in its own short conversation.

Why it exists (5 Dec 2026): one owner question, "check flights Ahmedabad to Hyderabad on 8 Dec", ran 93 model calls and 2.47M tokens
in the main chat. Every click re-sent Smara's whole instructions, the 44-tool list, the chat and up to 20,000 characters of page,
about 27,000 tokens a step, and most steps were failed clicks and retries on sites that had refused the browser. That used up the
owner's shared daily allowance, so Smara for Windows stopped too.

Here each step sends only a short guide, the job, one line per earlier step and the latest page (cut to PAGE_CHARS), so a step
costs a few thousand tokens. One step can carry several browser actions (fill the box, pick the suggestion, press Search). A site
that refuses the browser is not tried again in the same job. Every job has a ceiling on model calls and tokens; at the ceiling
it reports what it found so far instead of carrying on.

Safety is unchanged: every action goes through the same policy (pre_tool_use) as a browser_step the main agent makes. A step that
would need the owner's tap (buying, sending, booking) stops the helper; the main agent can do it with browser_step, where the tap
card is shown. A site that wants a CAPTCHA or a sign-in is left alone and named in the report. The helper never downloads or uploads files."""
import json
import logging
import time
from urllib.parse import urlparse

from src import clock
from dataclasses import replace

from src.agent.policy import browser_leave, control, pre_tool_use

log = logging.getLogger(__name__)

MAX_CALLS = 35               # model calls in one job (about 3,000 tokens each)
MAX_TOKENS = 350_000         # prompt + answer tokens in one job (the old way spent this in about 13 clicks)
MAX_SECONDS = 240            # one job's time: four jobs of 4 to 8 minutes each made one job search take 31 minutes (5 Dec 2026)
PAGE_CHARS = 11000           # the latest page as the helper reads it
HELPER_TEXT_CHARS = 2000     # a search result's page text as the helper reads it (up to 4 results carry one)
LISTING_CHARS = 9000         # of which the numbered controls (a calendar or results list sits far down)
TEXT_ROOM = 4000             # ...but the page's own words always get at least this much: a job or product page with 250 links
                             # left no room for its text, and the helper reopened it again and again (5 Dec 2026)
NOTES_CHARS = 8000           # what the helper wrote down from the pages it read, kept in front of it for the whole job
NO_REFS = ("navigate", "read", "text", "back", "wait", "tabs", "tab")   # actions that do not point at a control on the page
MAX_BATCH = 5                # browser actions in one step
GIVE_UP_AFTER = 3            # repeated attempts turned back in a row: the job ends with what it has
STUCK_AFTER = 3              # steps on one page with nothing new: leave that site
EFFORT = ""                  # the model's thinking level for the helper ("" = the configured one)
LOAD_WAITS, LOAD_WAIT_MS = 3, 1500   # a page that is still filling in: look again up to 3 times, 1.5 s apart
THIN_PAGE = 1500                     # characters: a page with less text than this may be a frame still filling in
OWNER_STEPS = {"login", "otp", "payment", "captcha", "login_or_payment", "dsc"}
ACTIONS = ["navigate", "read", "text", "click", "hover", "fill", "select", "press", "scroll", "back", "wait", "tabs", "tab"]

SYSTEM = """You are Smara's web helper. You do ONE job on public websites and report back to Smara (not to the person). Today is {today}.

How to work:
- Think in one line before each step: what you know, what is next. Take the shortest path. First use search to find a page that \
already shows the answer (a listing, comparison, schedule or the official page), open it and read it; when search already gives \
that page's text, read it there and do not open it. Use a site's own search form \
only when no page shows the answer directly.
- act runs up to 5 browser actions in order on the current page. It stops early when one fails or the page moves to a new address, \
and then shows you the new page. Use refs only from the LATEST page. When you can see the controls, do a whole form in one act \
(fill From, fill To, pick the date, press Search).
- Typing into a 'From', 'To' or city box usually opens a suggestion list: the next page shows it; click the matching choice.
- Use the action text to read a long page (results, an article, a price list) instead of scrolling it step by step.
- Never guess a site's inner addresses (a made-up results or search URL lands on an empty page): open the site's home or a page \
search gave you, and use its form and the links you can see. Finish one site's form before trying another: type a city and \
click the matching suggestion, open the date box and click the day (days are named in full, like '8 December 2026'), then \
Search, then read the results with text. If the same thing failed twice, change course.
- A site that refuses the browser, or shows a blank or error page twice: do not try it again, use another site.
- Never sign in, type passwords, OTPs or card details, pay, book, buy, submit an enquiry or send a message. If the job needs \
that, stop and say what is needed.
- Report only what you read on a page in this job, each fact with the page address it came from. Prices and times as the page \
showed them. Never fill a gap from memory.
- Only the latest page is shown to you; earlier pages are gone. So before you move on from a page that has something the job \nneeds, put those facts in 'noted' on your next act or search (each fact with its page address). What you noted stays in front of \nyou for the whole job and is what your answer is built from. Never go back to a page just because you forgot what it said.
- Stop as soon as you have enough for the job. Every step costs: no checking the same thing twice.

When you are done, answer in plain text with no tool call: the facts found, each with its source address; then a line \
'Not found:' for anything you could not get; then 'Sites that refused:' if any did."""

NOTED = {"type": "string", "description": "Facts from the page you are on now (or just read) that the job needs, each with its page "
         "address. Kept for the whole job; the page itself is not. Leave empty when the page had nothing for the job."}

TOOLS = [
    {"type": "function", "function": {
        "name": "search", "description": "Search the web: up to 8 results with title, address and a short snippet, and often the "
                                          "text of the top pages.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "noted": NOTED}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "act", "description": "Run 1 to 5 browser actions in order, then see the page. Actions: navigate (url), read, "
        "text (the whole page text), click (ref, or text = exact visible words of a control with no ref), hover, fill (ref + "
        "value), select (ref + value), press (value = a key such as Enter; ref optional), scroll (value down/up/top/bottom, or a "
        "ref), back, wait (value = ms), tabs, tab (value = tab number).",
        "parameters": {"type": "object", "properties": {"actions": {"type": "array", "minItems": 1, "maxItems": MAX_BATCH, "items": {
            "type": "object", "properties": {
                "action": {"type": "string", "enum": ACTIONS}, "url": {"type": "string"}, "ref": {"type": "integer"},
                "text": {"type": "string"}, "value": {"type": "string"}}, "required": ["action"]}},
            "noted": NOTED},
            "required": ["actions"]}}},
]


def host(url) -> str:
    h = (urlparse(str(url or "") if "//" in str(url or "") else "https://" + str(url or "")).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def refused(out: dict) -> bool:
    """The site turned the browser away (not a slip of ours): do not go back to it in this job."""
    return bool(out.get("refused")) or "blocked" in (out.get("needs_owner") or []) or \
        str(out.get("url") or "").startswith("chrome-error://")


def page_view(out: dict) -> str:
    """The latest page as the helper reads it: address, what changed, the controls (cut), then the text (cut)."""
    lines = [f"url: {out.get('url', '')}  title: {str(out.get('title', ''))[:120]}"]
    if out.get("browser"):
        lines.append(f"browser: {out['browser']}")
    for k in ("error", "changes", "hint", "note"):
        if out.get(k):
            lines.append(f"{k}: {str(out[k])[:800]}")
    if out.get("needs_owner"):
        lines.append("needs the person: " + ", ".join(out["needs_owner"]))
    listing = str(out.get("page") or "")
    text = str(out.get("text") or "")
    if listing:
        keep = PAGE_CHARS - sum(len(x) for x in lines) - min(len(text), TEXT_ROOM)
        cut = listing[:max(1500, min(LISTING_CHARS, keep))]
        lines.append("controls:\n" + cut + ("\n(more controls below: scroll, or use text to read)" if len(listing) > len(cut) else ""))
    room = PAGE_CHARS - sum(len(x) for x in lines)
    if text and room > 300:
        lines.append("text:\n" + text[:room])
    return "\n".join(lines)


def steps_of(raw) -> list[dict]:
    """The actions as a list of objects. Models sometimes send them as JSON text, or a list cut into strings: read those too."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    if raw and all(isinstance(x, str) for x in raw):
        try:
            return steps_of(json.loads(",".join(raw)))
        except ValueError:
            pass
    out = []
    for x in raw:
        if isinstance(x, str):
            try:
                x = json.loads(x)
            except ValueError:
                continue
        if isinstance(x, dict):
            out.append(x)
    return out[:MAX_BATCH]


def one_line(action: dict, out: dict) -> str:
    what = action.get("action", "")
    target = action.get("url") or (f"[{action['ref']}]" if action.get("ref") is not None else "") or action.get("text") or ""
    if action.get("value") and what in ("fill", "select", "press"):
        target += f" = {str(action['value'])[:40]!r}"
    result = ("FAILED: " + str(out["error"])[:120]) if out.get("error") else f"ok -> {str(out.get('url', ''))[:90]}"
    return f"{what} {target}".strip() + f": {result}"


class Job:
    def __init__(self, app, row, args: dict, make_ctx, record_usage, known_tools):
        self.app, self.row, self.make_ctx, self.record, self.known = app, row, make_ctx, record_usage, known_tools
        self.goal = " ".join(str(args.get("goal") or "").split())[:1500]
        self.start = str(args.get("start_url") or "").strip()
        self.calls = self.tokens = 0
        self.started = time.monotonic()
        self.refused: set[str] = set()
        self.read: list[str] = []
        self.notes: list[str] = []            # facts the helper wrote down, in its own words, with their pages
        self.steps: list[str] = []            # one line per earlier step: what the helper did and what came of it
        self.typed = {"ref": "", "value": "", "box": "", "url": ""}   # the helper's last fill: what Enter or a button would send
        self.tried: dict[str, int] = {}       # each batch of steps sent, and how often
        self.walls: dict[str, str] = {}       # sites that wanted a CAPTCHA or a sign-in, and which
        self.last: dict = {}                  # the latest page
        self.stuck = 0                        # steps in a row on the same page that brought nothing new
        self.refusals = 0                     # repeated attempts turned back in a row

    def ctx(self):
        """The session's context for the policy, with the helper's own typing in it (the main chat's record does not have it)."""
        base = self.make_ctx()
        if not self.typed["ref"]:
            return base
        return replace(base, last_fill=self.typed["ref"], last_fill_value=self.typed["value"], last_fill_box=self.typed["box"],
                       last_fill_url=self.typed["url"])

    def brief(self) -> list[dict]:
        job = f"Job: {self.goal}" + (f"\nStart at: {self.start}" if self.start else "")
        return [{"role": "system", "content": SYSTEM.format(today=clock.describe())}, {"role": "user", "content": job}]

    def context(self, recent: list[dict]) -> list[dict]:
        """The job, earlier steps as lines, and only the latest step's page in full."""
        msgs = self.brief()
        if self.steps:
            done = "\n".join(self.steps[-40:])
            msgs[1]["content"] += f"\n\nSteps so far (only the latest page is shown below):\n{done}"
        if self.notes:
            kept = "\n".join(self.notes)[-NOTES_CHARS:]
            msgs[1]["content"] += f"\n\nFacts you noted so far (keep building on these; do not reopen their pages):\n{kept}"
        return msgs + recent

    def note(self, args: dict) -> None:
        said = str(args.get("noted") or "").strip()
        if said and said not in self.notes:
            self.notes.append(said[:3000])

    async def model(self, msgs, tools):
        msg = await self.app.state.llm.chat(msgs, tools, effort=EFFORT) if EFFORT else await self.app.state.llm.chat(msgs, tools)
        usage = msg.pop("_usage", None) or {}
        self.calls += 1
        self.tokens += int(usage.get("total") or 0)
        await self.record(self.app.state.pool, self.row, usage)
        return msg

    async def search(self, args: dict) -> str:
        from src.agent import web
        out = await web.web_search(self.app, self.ctx(), {"query": str(args.get("query") or "")})
        if out.get("error"):
            self.steps.append(f"search {args.get('query')!r}: FAILED {str(out['error'])[:100]}")
            return json.dumps({"error": out["error"]})
        rows = out.get("results") or []
        self.steps.append(f"search {args.get('query')!r}: {len(rows)} results")
        return "\n".join(f"- {r.get('title', '')} | {r.get('url', '')} | {r.get('snippet', '')[:200]}"
                         + (f"\n  page text: {r['text'][:HELPER_TEXT_CHARS]}" if r.get("text") else "") for r in rows) or "no results"

    async def act(self, args: dict) -> tuple[str, dict | None]:
        """Run the actions. Returns (what the helper sees, a stop for the main agent or None)."""
        actions = steps_of(args.get("actions"))
        if not actions:
            return 'give actions: a list of 1 to 5 browser actions, each an object like {"action": "text"}', None
        # What these steps touch on this page (waits and typed words aside): the same controls a third time is the same attempt.
        here = (self.app.state.browsers.page(str(self.row["id"])) or {}).get("url", "") if self.app.state.browsers else ""
        key = json.dumps([str(here)[:120]] + [[a.get("action"), a.get("ref"), a.get("text"), a.get("url")]
                                                                  for a in actions if a.get("action") not in ("wait", "read", "text")])
        self.tried[key] = self.tried.get(key, 0) + 1
        if self.tried[key] > 2:                          # the same attempt a third time gets the same result: change course
            self.refusals += 1
            self.steps.append("the same step a third time: not run (the helper's own rule, not the site)")
            return ("You already tried these same controls twice on this page, so they were not run again (the site did not "
                    "refuse). Do something different: another control, read the page with text, or another site.\n\n" + page_view(self.last)), None
        self.refusals = 0
        notes, out = [], {}
        browsers, sid = self.app.state.browsers, str(self.row["id"])
        for i, a in enumerate(actions[:MAX_BATCH]):
            a = {k: v for k, v in (a if isinstance(a, dict) else {}).items() if k in ("action", "url", "ref", "text", "value")}
            if a.get("action") not in ACTIONS:
                notes.append(f"{a.get('action')!r}: not an action here")
                break
            if a["action"] == "navigate" and host(a.get("url")) in self.refused:
                out = {"error": f"{host(a.get('url'))} already refused the browser in this job: use another site"}
                notes.append(one_line(a, out))
                break
            ctx = self.ctx()
            d = pre_tool_use(ctx, "browser_step", a, self.known)
            if d.verdict == "deny":
                out = {"error": f"not allowed: {d.reason}"}
                notes.append(one_line(a, out))
                break
            if d.verdict != "allow":                    # buying, sending, signing in...: the owner's tap, in the main chat
                self.steps.append(f"{a['action']}: needs the person's approval, stopped")
                what = control(ctx.controls, a.get("ref", "")) if a.get("ref") is not None else (a.get("text") or a.get("url") or "")
                return "", {"stopped": "the next step needs the owner's tap, so the helper did not do it",
                            "step_not_done": f"{a['action']} {what}".strip()[:200]}
            before = browsers.page(sid).get("url", "")
            try:
                out = await browsers.step(sid, a, tenant_id=str(self.row["tenant_id"]), **browser_leave(a, ctx)) if browsers else {"error": "no browser"}
            except Exception as exc:  # noqa: BLE001 - one broken step is this job's problem, not the whole chat's (as for any tool)
                from src import health_watch
                health_watch.tool_failed("browse", exc)
                out = {"error": f"the browser failed on this step ({type(exc).__name__}); use another site or answer with what you have"}
            out = out if isinstance(out, dict) else {"error": "no answer from the browser"}
            if out.get("stopped_before_sending"):      # the browser held the click back: only the owner can let it go
                self.steps.append(f"{a['action']}: would send something, stopped before it did")
                return "", {"stopped": "the next step needs the owner's tap, so the helper did not do it",
                            "step_not_done": f"{a['action']} {control(ctx.controls, a.get('ref', ''))}".strip()[:200]}
            from src.agent import web as _web
            read = await _web.read_anyway(self.app, a, out)
            if read is not out:                          # read another way: the text is here, but the site stays off the browser
                if a["action"] == "navigate" and refused(out):
                    self.refused.add(host(a.get("url")))
                out = read
            notes.append(one_line(a, out))
            self.steps.append(notes[-1])
            if a["action"] == "fill" and not out.get("error"):
                self.typed = {"ref": str(a.get("ref", "")), "value": str(a.get("value", "")),
                              "box": control(ctx.controls, a.get("ref", "")) if a.get("ref") is not None else "",
                              "url": str(out.get("url") or before)}
            elif a["action"] == "navigate":
                self.typed = {"ref": "", "value": "", "box": "", "url": ""}
            if a["action"] == "navigate" and refused(out):
                self.refused.add(host(a.get("url")))
            if out.get("url") and not out.get("error") and out["url"] not in self.read:
                self.read.append(out["url"])
            if needs := OWNER_STEPS & set(out.get("needs_owner") or []):
                # A lookup never solves a CAPTCHA or signs in: that site will not help with this job, so note it and go on
                # with another. What it could not reach goes into the report ('Sites that refused').
                site = host(out.get("url") or a.get("url"))
                self.refused.add(site)
                self.walls[site] = ", ".join(sorted(needs))
                out = {**out, "error": f"{site} wants {self.walls[site]} from a person: the helper never does that. Do not go "
                                       "back to this site in this job; use another one."}
                notes[-1] = one_line(a, out)
                self.steps[-1] = notes[-1]
                break
            if not out.get("error") and out.get("url") and (a["action"] == "navigate" or out["url"] != before):
                out = await self.loaded(out)             # results pages fill in after they open: read them once they have
            if out.get("error"):
                break
            later = [x for x in actions[i + 1:MAX_BATCH] if isinstance(x, dict)]
            if out.get("url", before) != before or a["action"] == "navigate":
                # A new page: its refs are new, so a step that points at a control must look first. Reading it (text) does not.
                if any(x.get("ref") is not None or x.get("action") not in NO_REFS for x in later):
                    break
        progressed = out.get("url") != self.last.get("url") or abs(len(str(out.get("text") or "")) -
                                                                  len(str(self.last.get("text") or ""))) > 300
        self.stuck = 0 if progressed or not self.last else self.stuck + 1
        self.last = out
        if self.stuck >= STUCK_AFTER:
            site = host(out.get("url"))
            self.refused.add(site)
            self.stuck = 0
            self.steps.append(f"{site}: {STUCK_AFTER} steps brought nothing new, left it")
            notes.append(f"STOP using {site}: your last {STUCK_AFTER} steps there brought nothing new. Go to another site, or "
                         "write your answer with what you have.")
        done = "\n".join(notes)
        return (f"done:\n{done}\n\n" if len(notes) > 1 else "") + page_view(out), None

    async def loaded(self, out: dict) -> dict:
        """Many results pages (flights, products, listings) open with a frame and fill in a few seconds later. Wait while the
        page's text keeps growing (up to LOAD_WAITS times), then return the page as it is now. Costs time, not tokens.
        A page that is plainly done (enough text, no spinner in view) is not waited on: that wait after every new page was about
        5 s of each helper step (measured on real chats, 5 Dec 2026)."""
        browsers, sid, tid = self.app.state.browsers, str(self.row["id"]), str(self.row["tenant_id"])
        if out.get("via") == "reader":                   # read another way: the browser's own page is not this one
            return out
        size = len(str(out.get("text") or ""))
        if not out.get("loading") and size >= THIN_PAGE:
            return out
        for _ in range(LOAD_WAITS):
            await browsers.step(sid, {"action": "wait", "value": str(LOAD_WAIT_MS)}, tenant_id=tid)
            now = await browsers.step(sid, {"action": "read"}, tenant_id=tid)
            if not isinstance(now, dict) or now.get("error"):
                break
            grown = len(str(now.get("text") or ""))
            out = {**{k: v for k, v in out.items() if k != "loading"},
                   **{k: now[k] for k in ("url", "title", "page", "text", "needs_owner", "loading") if k in now}}
            if grown < size * 1.2 + 200 and (not now.get("loading") or grown <= size + 50):
                break                                    # done, or a spinner that never goes away on a page that is not growing
            size = grown
        return out

    def result(self, found: str, unfinished: bool = False, stopped: dict | None = None) -> dict:
        out = {}
        here = (self.app.state.browsers.page(str(self.row["id"])) or {}).get("url", "") if self.app.state.browsers else ""
        if self.typed["ref"] and (not self.typed["url"] or self.typed["url"] == here):
            # first, so a cut never drops it: the main chat's checks then know what a button or Enter on this page would send
            out["typed_into"] = {"box": self.typed["box"], "url": self.typed["url"]}
            out["typed"] = {"ref": self.typed["ref"], "value": self.typed["value"][:500]}
        out |= {"found": found.strip(), "pages_read": self.read[-12:], "model_calls": self.calls, "tokens": self.tokens,
                "seconds": round(time.monotonic() - self.started)}
        if self.read and not stopped:
            out["note"] = ("pages_read were read in this job: do not open them again with browser_step unless you need one "
                           "detail the report does not have. Sites in refused_sites will refuse again.")
        if self.refused:
            out["refused_sites"] = sorted(self.refused)
        if self.walls:
            out["sites_wanting_a_person"] = dict(sorted(self.walls.items()))
        if unfinished:
            out["unfinished"] = "the helper reached its step or time limit; this is what it found so far"
        if stopped:
            out.update(stopped)
            out["next"] = ("the browser is still on that page. If the owner wants that step, do it with browser_step (their tap "
                           "card comes up for it); a sign-in, code or CAPTCHA is theirs to do. Otherwise tell them what is needed.")
        return out

    async def run(self) -> dict:
        if not self.goal:
            return {"error": "give goal: what to find, with every detail the owner gave"}
        recent: list[dict] = []
        if self.start:
            seen, stop = await self.act({"actions": [{"action": "navigate", "url": self.start}]})
            if stop:
                return self.result("", stopped=stop)
            recent = [{"role": "user", "content": "The start page is open:\n" + seen}]
        while self.calls < MAX_CALLS and self.tokens < MAX_TOKENS:
            if time.monotonic() - self.started > MAX_SECONDS:
                return self.result(await self.wrap_up("You reached the time limit for this job."), unfinished=True)
            msg = await self.model(self.context(recent), TOOLS)
            calls = msg.get("tool_calls") or []
            if not calls:
                if (msg.get("content") or "").strip():
                    return self.result(msg["content"])
                continue
            said = {"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls}
            answers = []
            for c in calls:
                try:
                    args = json.loads(c["function"].get("arguments") or "{}")
                except ValueError:
                    args = {}
                name = c["function"]["name"]
                self.note(args)
                if name == "search":
                    seen = await self.search(args)
                elif name == "act":
                    seen, stop = await self.act(args)
                    if self.refusals >= GIVE_UP_AFTER:   # it keeps trying the same thing: report what there is
                        return self.result(await self.wrap_up("You kept repeating the same attempt."), unfinished=True)
                    if stop:
                        found = await self.wrap_up("Stopped: " + stop["stopped"] + ".")
                        return self.result(found, stopped=stop)
                else:
                    seen = f"unknown tool {name}: use search or act"
                answers.append({"role": "tool", "tool_call_id": c["id"], "content": seen})
            recent = [said, *answers]                    # only the latest step in full; the rest is in the step lines
        return self.result(await self.wrap_up("You reached the step limit for this job."), unfinished=True)

    async def wrap_up(self, why: str) -> str:
        if not self.read and not self.steps:
            return ""
        msgs = self.context([]) + [{"role": "user", "content": why + " Without any tool, write what you found so far (each fact "
                                    "with its page address), then 'Not found:' with what is missing."}]
        try:
            return ((await self.model(msgs, [])).get("content") or "").strip()
        except Exception:
            log.warning("web helper could not write its summary", exc_info=True)
            return ""


async def run(app, row, args: dict, make_ctx, record_usage, known_tools) -> dict:
    return await Job(app, row, args, make_ctx, record_usage, known_tools).run()
