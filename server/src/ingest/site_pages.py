"""Layout for Smara's public pages (home, privacy, terms, data deletion) and the few files they load.

Every link and file path is relative, so the same page works at the site root and behind a path prefix such as /smara/.
The pages load nothing from other companies. Smara's public WhatsApp number comes from SMARA_WA_NUMBER and is never
written into the code.
"""
import hashlib
import html
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from src import identity

WEB = Path(__file__).resolve().parent.parent / "website"
EMAIL = identity.EMAIL
FILES = {"site.css": "text/css; charset=utf-8", "site.js": "text/javascript; charset=utf-8",
         "mark.svg": "image/svg+xml", "icon.png": "image/png"}
VERSION = hashlib.sha256(b"".join((WEB / name).read_bytes() for name in FILES)).hexdigest()[:10]
CHAT_ICON = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 11.5a8.4 8.4 0 0 1-12.3 7.4L3 21l2.1-5.5'
             'A8.4 8.4 0 1 1 21 11.5Z"/></svg>')
HOME_TITLE = "Smara: an AI agent that learns how you work"
DESCRIPTION = ("Smara is an AI agent on WhatsApp and Telegram for students, working people, business owners and anyone "
               "curious. It asks what you do, learns how you work, then does the work: writing, files, research, plans and "
               "reminders. It asks before it changes anything, and it writes messages for you to send yourself.")


def _setting(request: Request, name: str, default: str = "") -> str:
    return str(getattr(getattr(request.app.state, "settings", None), name, "") or default)


def entry(request: Request) -> dict[str, str]:
    """Where the main button leads, and the truth about how someone new gets in."""
    number = _setting(request, "smara_wa_number")
    if not number.isdigit():
        return {"href": f"mailto:{EMAIL}?subject=Smara%20early%20access", "label": "Ask for early access", "short": "Early access",
                "kind": " plain", "target": "", "copy": "", "note": "Smara is in early access and free during this period.",
                "steps": f"Smara is in early access and free during this period. To join, write to us at {EMAIL}."}
    href = f"https://wa.me/{number}?text=Hi"
    found = {"href": href, "label": "Message Smara on WhatsApp", "short": "Message on WhatsApp", "kind": "",
             "target": ' target="_blank" rel="noopener"',
             "copy": f'<button type="button" class="copy js-only" data-copy="{href}">Copy WhatsApp link</button>'}
    if _setting(request, "signup_mode", "invite") == "open":
        found["note"] = "Free during early access. Send “Hi” to start."
        found["steps"] = "Send “Hi” on WhatsApp and start right away. Smara is free during early access, with daily limits."
    else:
        found["note"] = "Early access is by invite. Send “Hi” to join the waitlist."
        found["steps"] = ("Send “Hi” on WhatsApp. Access is by invite for now, so you join the waitlist, and Smara messages "
                          "you when you are in. WhatsApp does not always let a business write first: if you have not heard "
                          "in a few days, send “Hi” again. If you have a code, send JOIN followed by the code.")
    return found


def page(request: Request, title: str, body: str, *, home: bool = False) -> HTMLResponse:
    way_in = entry(request)
    links = ([("#abilities", "What it does"), ("#how", "How it works"), ("#safety", "Safety"), ("privacy", "Privacy")] if home
             else [("./", "Home"), ("privacy", "Privacy"), ("terms", "Terms"), ("data-deletion", "Delete your data")])
    nav = "".join(f'<a href="{href}">{label}</a>' for href, label in links)
    base = _setting(request, "public_base_url").rstrip("/")        # link previews need a full address for the picture
    picture = f'<meta property="og:image" content="{html.escape(base)}/site/icon.png">' if base else ""
    return HTMLResponse(f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="description" content="{DESCRIPTION}">
<meta name="theme-color" content="#f7f5ef" media="(prefers-color-scheme: light)"><meta name="theme-color" content="#101512" media="(prefers-color-scheme: dark)">
<meta property="og:type" content="website"><meta property="og:title" content="{html.escape(title)}"><meta property="og:description" content="{DESCRIPTION}">{picture}
<link rel="icon" href="site/mark.svg">
<link rel="stylesheet" href="site/site.css?v={VERSION}">
<script src="site/site.js?v={VERSION}"></script></head>
<body><a class="skip" href="#main">Skip to content</a>
<header class="top"><div class="wrap"><a class="brand" href="./"><img src="site/mark.svg" alt="" width="32" height="32">Smara</a>
<nav aria-label="Pages">{nav}</nav>
<a class="btn btn-primary{way_in['kind']}" href="{way_in['href']}"{way_in['target']}>{CHAT_ICON}<span>{way_in['short']}</span></a></div></header>
<main id="main">{body}</main>
<footer class="foot"><div class="wrap"><p>Smara is a product of <a href="https://www.syntarus.com/pages/contact">Syntarus</a>. Questions: <a href="mailto:{EMAIL}">{EMAIL}</a></p>
<nav aria-label="Policies"><a href="/smara/windows">Windows app</a><a href="/smara/android">Android app</a><a href="privacy">Privacy</a><a href="terms">Terms</a><a href="data-deletion">Delete your data</a></nav></div></footer>
</body></html>""")


def home_page(request: Request) -> HTMLResponse:
    way_in = entry(request)
    body = (WEB / "home.html").read_text(encoding="utf-8")
    for mark, value in (("__WA_HREF__", way_in["href"]), ("__WA_TARGET__", way_in["target"]), ("__CTA__", way_in["label"]),
                        ("__CHAT_ICON__", CHAT_ICON), ("__JOIN_NOTE__", way_in["note"]), ("__JOIN_STEPS__", way_in["steps"]),
                        ("__COPY_LINK__", way_in["copy"]), ("__EMAIL__", EMAIL)):
        body = body.replace(mark, value)
    return page(request, HOME_TITLE, body, home=True)


def asset(name: str) -> FileResponse:
    if name not in FILES:                                   # only these four files; nothing else on disk is reachable
        raise HTTPException(status_code=404)
    return FileResponse(WEB / name, media_type=FILES[name], headers={"Cache-Control": "public, max-age=86400"})
