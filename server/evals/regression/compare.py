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
    return 1 if d["regressions"] else 0


if __name__ == "__main__":
    sys.exit(main())
