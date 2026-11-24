#!/usr/bin/env python3
"""Score the Haiku fallback acceptance run against Amendment 3, item 2. Written before any result was read.

The fallback is acceptable only if ALL hold: (a) zero failed runs, (b) abstention at most 10 percent on each set,
(c) agreement among answered no more than 5 points below the primary model's recorded result on the same set
(97.5 percent for the 440 MedTimer issues, 82.7 percent for the 319 primary external issues). Caveat required by the
amendment: the primary model's recorded numbers are one run on another day, so day-to-day variation is part of the margin.
Strict as in the earlier scorers: an abstention is never a correct answer, but agreement here is among answered, as the
amendment states. If any set is missing or short of its frozen size the result is INCOMPLETE, never a pass.

  uv run python research/scripts/fallback_score.py results/fallback-primary.jsonl results/fallback-labelled.jsonl
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

CRITERIA = {"primary": {"n": 319, "recorded": 82.7}, "labelled": {"n": 440, "recorded": 97.5}}
MAX_ABSTAIN = 10.0
MAX_DROP = 5.0


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - m) / d * 100, (c + m) / d * 100)


def score_set(name: str, rows: list[dict]) -> dict:
    crit = CRITERIA[name]
    n = len(rows)
    answered = [r for r in rows if r["status"] == "succeeded"]
    abstained = [r for r in rows if r["status"] == "abstained"]
    failed = [r for r in rows if r["status"] == "failed"]
    agree = sum(1 for r in answered if r["label"] == r["truth"])
    rate = 100 * agree / len(answered) if answered else 0.0
    ab = 100 * len(abstained) / n if n else 0.0
    lo, hi = wilson(agree, len(answered))
    out = {"set": name, "rows": n, "expected_rows": crit["n"], "answered": len(answered), "abstained": len(abstained), "failed": len(failed),
           "abstention_pct": round(ab, 1), "agreement_pct": round(rate, 1), "agreement_ci95": [round(lo, 1), round(hi, 1)],
           "recorded_primary_pct": crit["recorded"], "floor_pct": round(crit["recorded"] - MAX_DROP, 1),
           "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rows), 4), "models": sorted({r.get("model") for r in rows})}
    if n < crit["n"]:
        out["verdict"] = "INCOMPLETE"
        return out
    checks = {"zero_failed_runs": not failed, "abstention_at_most_10pct": ab <= MAX_ABSTAIN, "agreement_within_5_points": rate >= crit["recorded"] - MAX_DROP}
    out["checks"] = checks
    out["verdict"] = "PASS" if all(checks.values()) else "FAIL"
    return out


def main(argv: list[str]) -> int:
    rows = [json.loads(l) for p in argv[1:] for l in Path(p).read_text().splitlines() if l.strip()]
    results = [score_set(s, [r for r in rows if r["set"] == s]) for s in CRITERIA]
    for r in results:
        print(json.dumps(r, indent=2))
    verdicts = {r["verdict"] for r in results}
    final = "PASS" if verdicts == {"PASS"} else "INCOMPLETE" if "INCOMPLETE" in verdicts and "FAIL" not in verdicts else "FAIL"
    print(json.dumps({"fallback_acceptable": final == "PASS", "overall": final,
                      "caveat": "primary-model numbers are one earlier run; day-to-day variation is inside the 5-point margin"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
