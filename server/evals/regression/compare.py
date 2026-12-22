"""Compare two regression reports: the code that is live now (before) and the change (after).

    python -m evals.regression.compare before.json after.json

A REGRESSION is a scenario that passed before and FAILS after. It blocks the release. A scenario that was already failing
before is not caused by the change: it is listed, not blocked on. Exit code 1 when there is a regression.
"""
from __future__ import annotations

import json
import sys

RANK = {"PASS": 0, "GAP": 0, "FLAKY": 1, "FAIL": 2}


def compare(before: dict, after: dict) -> dict:
    b, a = before["scenarios"], after["scenarios"]
    out = {"regressions": [], "worse": [], "fixed": [], "still_failing": [], "new": [], "missing": sorted(set(b) - set(a))}
    for name, r in a.items():
        was = b.get(name)
        now = r["status"]
        if was is None:
            out["new"].append((name, now))
            continue
        old = was["status"]
        if now == "FAIL" and RANK[old] == 0:
            out["regressions"].append((name, old, now, first_failure(r)))
        elif RANK[now] > RANK[old]:
            out["worse"].append((name, old, now, first_failure(r)))
        elif RANK[now] < RANK[old]:
            out["fixed"].append((name, old, now))
        elif now == "FAIL":
            out["still_failing"].append((name, first_failure(r)))
    return out


def first_failure(r: dict) -> str:
    for run in r["runs"]:
        for c in run["checks"]:
            if c["hard"] and not c["ok"]:
                return f"{c['check']}: {c['detail'][:160]}"
    return ""


# Rs per million tokens for the live model (Dec 2026): new input, input the provider had cached, output.
RUPEES = {"new": 126, "cached": 20, "completion": 390}


def style(report: dict) -> dict:
    """How the first run of every scenario talked and what it cost: per reply and per message. {} for a report without token counts."""
    from evals.regression.checks import EMOJI, MENU
    runs = [r["runs"][0] for r in report["scenarios"].values() if r["runs"]]
    turns = [t for r in runs for t in r["turns"] if t["replies"]]
    used = {k: sum((r.get("used") or {}).get(k, 0) for r in runs) for k in ("calls", "prompt", "cached", "completion")}
    if not turns or not used["calls"]:
        return {}
    said = ["\n".join(t["replies"]) for t in turns]
    rupees = ((used["prompt"] - used["cached"]) * RUPEES["new"] + used["cached"] * RUPEES["cached"]
              + used["completion"] * RUPEES["completion"]) / 1e6
    n = len(turns)
    return {"messages answered": n, "characters per answer": round(sum(map(len, said)) / n),
            "median characters": sorted(map(len, said))[n // 2], "answers with an emoji %": round(100 * sum(bool(EMOJI.search(s)) for s in said) / n),
            "answers ending in a menu": sum(bool(MENU.search(s)) for s in said), "model calls per message": round(used["calls"] / n, 2),
            "input tokens per call": round(used["prompt"] / used["calls"]), "from the cache %": round(100 * used["cached"] / max(used["prompt"], 1)),
            "output tokens per call": round(used["completion"] / used["calls"]), "Rs per message": round(rupees / n, 2)}


def style_text(before: dict, after: dict) -> str:
    """Both reports side by side, on the scenarios both ran."""
    both = set(before["scenarios"]) & set(after["scenarios"])
    b, a = (style({"scenarios": {k: v for k, v in r["scenarios"].items() if k in both}}) for r in (before, after))
    return "\n".join(f"  {k:26} {b[k]:>10} -> {a[k]}" for k in b) if a and b else ""


def text(d: dict) -> str:
    lines = []
    for key, title in (("regressions", "REGRESSIONS (passed before, fail now: do not release)"),
                       ("worse", "Worse but not failing (look at these)"), ("still_failing", "Failing before and after (not caused by this change)"),
                       ("fixed", "Better than before"), ("new", "New scenarios"), ("missing", "Not run this time")):
        if d[key]:
            lines.append(title + ":")
            lines += ["  " + " | ".join(str(x) for x in (row if isinstance(row, tuple) else (row,))) for row in d[key]]
    return "\n".join(lines) or "No differences."


def main() -> int:
    with open(sys.argv[1], encoding="utf-8") as f:
        before = json.load(f)
    with open(sys.argv[2], encoding="utf-8") as f:
        after = json.load(f)
    d = compare(before, after)
    print(text(d))
    if how := style_text(before, after):
        print("How it talked and what it cost (first run of each scenario, before -> after):\n" + how)
    return 1 if d["regressions"] else 0


if __name__ == "__main__":
    sys.exit(main())
