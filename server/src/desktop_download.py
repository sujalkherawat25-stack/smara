"""Smara Desktop (Windows) download.

The installer is public: the page at /windows has the button and /desktop/windows (src/desktop_updates.py) serves the current
installer. Signing in is what is private: the app shows a code that only the person's own WhatsApp or Telegram chat can confirm.
Writing "desktop" in chat gets the page's address and those steps. (The one-time links of the first beta are gone; their table stays,
empty of use, and is erased with the rest of a person's data.)
"""
from src.desktop_updates import manifest

COMMANDS = frozenset({"desktop", "download desktop", "desktop download", "smara desktop", "download smara desktop",
                      "windows app", "download windows app", "desktop app", "get desktop"})
NOT_READY = "The Windows app is not ready to download yet. Please ask again in a few days."
UNSIGNED = ("Windows may show a blue warning (\"Windows protected your PC\") because the installer is not signed with a paid "
            "Windows certificate yet. If you downloaded it from this page, click More info, then Run anyway.")


def is_command(cmd: str) -> bool:
    return cmd in COMMANDS


async def reply_for(app, tenant_id: str) -> str:
    """What the chat answers to "desktop": the public download address and how to sign in, or that there is no release yet."""
    if manifest(app) is None:
        return NOT_READY
    base = app.state.settings.public_base_url.rstrip("/")
    return (f"Download Smara Desktop for Windows: {base}/windows\n\n{UNSIGNED}\n\n"
            "After installing, open it and press Sign in. It shows a short code: send me \"login\" followed by that code from this "
            "chat, and answer YES when I ask. Nobody can sign in to your account without that.")
