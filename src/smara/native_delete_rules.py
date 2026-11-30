"""Every delete the PC agent runs as a command waits for the owner's OK.

The native runtime runs commands inside the project folder without asking (its sandbox keeps them there). Deleting is the
exception: these command rules make every delete command, in PowerShell or cmd, raise the same approval card as any other
step that needs the owner. The rules file is rewritten at every start, so an edited or missing copy never lasts.
"""
from __future__ import annotations

from pathlib import Path

RULES_NAME = "smara-confirm-delete.rules"


def _casings(*words: str) -> list[str]:
    """PowerShell and cmd ignore case, the rules do not: the spellings a model actually writes."""
    out: list[str] = []
    for w in words:
        lead = len(w) - len(w.lstrip("/-"))              # '/delete' -> '/Delete', not '/delete' again
        for v in (w, w.lower(), w.upper(), w[:lead] + w[lead:lead + 1].upper() + w[lead + 1:].lower()):
            if v not in out:
                out.append(v)
    return out


# Programs whose every use deletes something.
DELETE_PROGRAMS = _casings("Remove-Item", "ri", "rm", "rmdir", "rd", "del", "erase", "unlink", "Clear-RecycleBin",
                           "Clear-Content", "clc", "Remove-ItemProperty", "rp", "Unregister-ScheduledTask",
                           "Unregister-ScheduledJob", "Remove-Job", "Remove-Printer", "Uninstall-Package", "Remove-AppxPackage",
                           "shred", "trash", "srm", "wipe")
# Programs that delete only with a given first argument.
DELETE_SUBCOMMANDS = (
    (_casings("schtasks", "schtasks.exe"), _casings("/delete", "-delete")),
    (_casings("reg", "reg.exe"), _casings("delete")),
    (_casings("git"), ["rm", "clean"]),
    (_casings("winget"), _casings("uninstall", "remove")),
    (_casings("cipher", "cipher.exe"), _casings("/w")),
    (_casings("vssadmin"), _casings("delete")),
    (_casings("wmic"), _casings("delete")),
)
WHY = ("Deleting needs the owner's OK: Smara asks before removing any file, folder, task or setting.")


def _q(words: list[str]) -> str:
    return "[" + ", ".join('"' + w.replace('"', '') + '"' for w in words) + "]"


def rules_text() -> str:
    lines = ["# Written by Smara at every start. Every delete command asks the owner first.", ""]
    lines.append(f'prefix_rule(pattern=[{_q(DELETE_PROGRAMS)}], decision="prompt", justification="{WHY}")')
    for programs, first in DELETE_SUBCOMMANDS:
        lines.append(f'prefix_rule(pattern=[{_q(programs)}, {_q(first)}], decision="prompt", justification="{WHY}")')
    return "\n".join(lines) + "\n"


def write(home: Path) -> Path:
    """Put the rules in <native home>/rules, where the runtime loads its user command rules."""
    folder = home / "rules"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / RULES_NAME
    text = rules_text()
    if not path.is_file() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")
    return path
