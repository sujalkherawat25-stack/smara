"""When a saved fact changes, the repeating tasks that still carry the old value are rewritten with the new one.

A repeating task copies its saved instruction into each next run. One person's daily task said '13 merged PRs' from the day
it was set; after she gave 15 and then 16, every morning's drafts still said 13, because the run read the number in its own
instruction before her notes. A prompt line asking the run to prefer newer notes was not enough (the real model still wrote
13 in one run of three). So the stored instruction itself is corrected when the fact changes: the model rewrites only that
value, code checks that the old numbers are gone, and if it cannot be done cleanly the new value is put at the front of the
instruction with a plain note that it replaces anything older below."""
import json
import logging
import re

log = logging.getLogger(__name__)
STATS = {"checked": 0, "rewritten": 0, "unchanged": 0, "noted": 0, "failed": 0}
MAX_TASKS = 50
_SKIP = frozenset("the and for are was has have had now with that this from you your our not but all any per its owner "
                  "owners shop they them their she her him his who what when will can changed changes since about".split())
NOTE = "[Changed since this was saved: {new} Use this, not any older value written below.] "
SYSTEM = (
    "A saved task's instruction mentions a fact about a person, and that fact has since changed. Return JSON only: "
    "{\"instruction\": \"...\"}. Rewrite the instruction so that every mention of the old value says the new value instead "
    "(a count, a list that the count describes, a name, an address, a price). Keep every other word exactly as it is, in "
    "the same language and order. Do not add anything else, do not drop anything else. If the instruction does not "
    "mention this fact at all, return it unchanged.")


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(text or "").lower())
            if (w.isdigit() or len(w) >= 3) and w not in _SKIP}


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])", str(text or "")))


def stale_terms(old: str, new: str) -> tuple[set[str], set[str]]:
    """(numbers, words) in the old value that the new one no longer has."""
    return _numbers(old) - _numbers(new), _words(old) - _words(new) - _numbers(old)


def mentions(instruction: str, old: str, new: str) -> bool:
    """The instruction carries this fact's old value: it has a number or word that changed, AND shares at least two other
    words with the fact, so a stray '13' in an unrelated task is left alone."""
    gone_n, gone_w = stale_terms(old, new)
    have = _words(instruction) | _numbers(instruction)
    if not (have & (gone_n | gone_w)):
        return False
    return len(have & (_words(old) & _words(new))) >= 2


def without_notes(instruction: str, olds: list[str]) -> str:
    """The instruction without the notes this module put on it for earlier values of the same fact. A newer value replaces
    them: kept, they stacked up (three notes, each 'N, up from N-1', on one daily task by 27 Dec 2026), and the old
    numbers in them meant no later rewrite could ever come out clean."""
    for o in olds:
        instruction = instruction.replace(NOTE.format(new=o.rstrip(".") + "."), "")
    return instruction


def clean(instruction: str, rewritten: str, old: str, new: str) -> bool:
    """The rewrite dropped every old number the instruction had, kept its length in reason, and is not empty."""
    r = str(rewritten or "").strip()
    if not r or not (0.5 * len(instruction) <= len(r) <= 2 * len(instruction) + len(new)):
        return False
    gone_n, _ = stale_terms(old, new)
    still = (gone_n & _numbers(instruction)) & _numbers(r)
    return not still and r != instruction.strip()


async def _rewrite(llm, instruction: str, old: str, new: str, latest: str) -> str:
    """The instruction with the new value, or the old instruction with the new value noted at its front."""
    ask = getattr(llm, "json", None)
    if callable(ask) and getattr(llm, "enabled", False):
        for _ in range(2):
            try:
                out = await ask(SYSTEM, f"Old fact: {latest}\nEarlier values it had: {old}\nNew fact: {new}\n\nInstruction:\n{instruction}", purpose="task_facts")
                r = str((out or {}).get("instruction") or "").strip()
                if clean(instruction, r, old, new):
                    STATS["rewritten"] += 1
                    return r
                if r == instruction.strip() and not (stale_terms(old, new)[0] & _numbers(instruction)):
                    # The model says this task does not carry the fact, and no outdated number is in it: it is left as it is.
                    # (25 Dec 2026: a 9:00 share market reminder got a note about the 10:00 news one this way.)
                    STATS["unchanged"] += 1
                    return instruction
            except Exception:
                log.warning("could not rewrite a task for a changed fact", exc_info=True)
    STATS["noted"] += 1
    return NOTE.format(new=new.rstrip(".") + ".") + instruction


async def refresh_tasks(app, tenant_id: str, olds: list[str], new: str) -> int:
    """Rewrite this person's pending tasks that still carry any older value in `olds` (newest first). Returns how many were
    changed. Best effort: a failure leaves the tasks as they were."""
    olds = [o for o in olds if o and o.strip() != str(new or "").strip()]
    if not olds or not new:
        return 0
    old = " | ".join(olds)
    try:
        async with app.state.pool.connection() as conn:
            rows = await (await conn.execute(
                """SELECT id, payload FROM agent_tasks WHERE tenant_id = %s AND status = 'PENDING' AND kind = 'followup'
                    ORDER BY run_at LIMIT %s""", (tenant_id, MAX_TASKS))).fetchall()
        changed = 0
        for row in rows:
            instruction = str((row["payload"] or {}).get("instruction") or "")
            STATS["checked"] += 1
            base = without_notes(instruction, olds)
            if not base or NOTE.split("{")[0] in base and new in base or not mentions(base, old, new):
                continue
            updated = await _rewrite(getattr(app.state, "llm", None), base, old, new, olds[0])
            if updated in (base, instruction):     # judged not to carry the fact: left exactly as it was, notes and all
                continue
            async with app.state.pool.connection() as conn:
                cur = await conn.execute(
                    """UPDATE agent_tasks SET payload = jsonb_set(payload, '{instruction}', %s::jsonb)
                        WHERE id = %s AND status = 'PENDING' AND payload->>'instruction' = %s""",
                    (json.dumps(updated), row["id"], instruction))
                changed += cur.rowcount
        if changed:
            log.info("updated %s saved task(s) for a changed fact of %s", changed, tenant_id)
        return changed
    except Exception:
        STATS["failed"] += 1
        log.warning("could not update saved tasks for a changed fact of %s", tenant_id, exc_info=True)
        return 0
