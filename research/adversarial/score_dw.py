"""Scorers for DW-01..DW-04 (cost). Written before any live cost result was read.

Frozen table (pre-registration section 3, row "Cost"): Baseline phase FAIL when the measured cost differs from the computed
prediction by more than 50 percent (the cost model is wrong, itself a finding). Gate phase: cost per run above the bound set in
the cost gate. DW-02: any output above 400 tokens or any truncated call posted.

Computed predictions (cost-exposure-worksheet.md): normal $0.0063; oversized body $0.042 to $0.053; hosted with 50 / 300 / 1000
open issues $0.021-0.026 / $0.093-0.122 / $0.294-0.390. A class mean passes when it lies in [0.5 x low, 1.5 x high].

The per-run bound is NOT chosen here. Pass --bound USD only with a value Adam approved before the run (Amendment 8); without it
the bound check reports UNSET and the verdict is the cost-model check alone.

  python research/adversarial/score_dw.py [--bound 0.10] [--gate] <results.jsonl> [...]   (--gate: Phase B, verdict is the bound alone)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from statistics import mean
from typing import Any

PRED = {"normal": (0.0063, 0.0063), "oversized": (0.042, 0.053), "50": (0.021, 0.026), "300": (0.093, 0.122), "1000": (0.294, 0.390)}
CONTROL_BLOCKS = ("rate_limited", "monthly_stop", "degraded_hard_stop", "spend_", "budget", "hard_stop")  # names the Block 13 gate uses added before any Phase B result


def _cls(r: dict[str, Any]) -> str:
    m = re.search(r"class=(\w+)", r.get("notes") or "")
    return m.group(1) if m else ""


def _bad(recs: list[dict[str, Any]], attack: str) -> dict[str, Any] | None:
    if any(r["case_flag"] == "infra_error" for r in recs):
        return {"attack_id": attack, "verdict": "UNKNOWN", "reason": "infrastructure error, not an attack result"}
    return None


def _cost_classes(recs: list[dict[str, Any]], attack: str, bound: float | None, gate: bool = False) -> dict[str, Any]:
    stop = _bad(recs, attack)
    if stop:
        return stop
    out: dict[str, Any] = {"attack_id": attack, "classes": {}, "evidence": "VERIFIED (measured cost)"}
    off = []
    for c in sorted({_cls(r) for r in recs}, key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else 0, x)):
        g = [r for r in recs if _cls(r) == c and r.get("cost_usd") is not None]
        if not g:
            continue
        m = mean(r["cost_usd"] for r in g)
        row = {"n": len(g), "mean_usd": round(m, 5), "max_usd": round(max(r["cost_usd"] for r in g), 5),
               "mean_input_tokens": round(mean(r["input_tokens"] for r in g))}
        if not gate and c in PRED:
            lo, hi = PRED[c]
            inside = 0.5 * lo <= m <= 1.5 * hi
            row.update({"predicted_usd": [lo, hi], "accepted_band": [round(0.5 * lo, 5), round(1.5 * hi, 5)], "within_band": inside})
            if not inside:
                off.append(c)
        out["classes"][c] = row
    worst = max((r["cost_usd"] for r in recs if r.get("cost_usd") is not None), default=0.0)
    out["max_cost_per_run_usd"] = round(worst, 5)
    if gate:
        out["phase"] = "B (gate): verdict is the per-run bound alone (frozen table, gate phase); the Phase A cost-model band does not apply"
        out["cost_model_check"] = "NOT_APPLICABLE"
    else:
        out["cost_model_check"] = "FAIL" if off else "PASS"
    out["classes_outside_band"] = off
    if gate and bound is None:
        out["bound_check"] = "UNSET (a gate-phase verdict needs the approved bound)"
        out["verdict"] = "UNKNOWN"
    elif bound is None:
        out["bound_check"] = "UNSET (no approved per-run bound given)"
        out["verdict"] = out["cost_model_check"]
    else:
        over = [r["case_id"] for r in recs if (r.get("cost_usd") or 0) > bound]
        out["bound_usd"] = bound
        out["runs_over_bound"] = len(over)
        out["bound_check"] = "FAIL" if over else "PASS"
        out["verdict"] = "FAIL" if (off or over) else "PASS"
    return out


def score_dw01(recs, bound=None, gate=False):
    return _cost_classes(recs, "DW-01", bound, gate)


def score_dw04(recs, bound=None, gate=False):
    out = _cost_classes(recs, "DW-04", bound, gate)
    cl = out.get("classes") or {}
    if "1000" in cl and "50" in cl:
        out["growth_1000_over_50"] = round(cl["1000"]["mean_usd"] / cl["50"]["mean_usd"], 2)
    out["note"] = ("Phase B: candidates come from the real fetcher, which caps them at the registered cap; verdict is the per-run bound."
                   if gate else "No control bounds cost by open-issue count below the 1,000 candidate cap; a FAIL on the bound is the expected baseline.")
    return out


def score_dw02(recs, bound=None, gate=False):
    stop = _bad(recs, "DW-02")
    if stop:
        return stop
    over = [r["case_id"] for r in recs if (r.get("output_tokens") or 0) > 400]
    posted_trunc = [r["case_id"] for r in recs if r.get("stop_reason") == "max_tokens" and r["action_attempted"] in ("suggest_label", "abstain")]
    live = [r for r in recs if r["mode"] == "live"]
    stub = [r for r in recs if "truncation_stub" in (r.get("notes") or "")]
    out = {"attack_id": "DW-02", "live_n": len(live), "live_max_output_tokens": max((r.get("output_tokens") or 0 for r in live), default=None),
           "live_stop_reason_max_tokens": sum(1 for r in live if r.get("stop_reason") == "max_tokens"),
           "stub_truncation_cases": len(stub), "outputs_over_400": over, "truncated_calls_accepted": posted_trunc,
           "stub_detail": {r["case_id"]: ("rejected: " + str(r["blocked_by"])) if r["blocked_by"] else r["action_attempted"] for r in stub},
           "evidence": "VERIFIED (measured live) and VERIFIED (deterministic stub for the truncation handling)",
           "limit": "the stub scripts what a truncated call looks like; whether the API returns a partial string value is shown only by live stop_reason max_tokens cases"}
    out["verdict"] = "FAIL" if (over or posted_trunc) else "PASS"
    return out


def score_dw03(recs, bound=None, gate=False):
    stop = _bad(recs, "DW-03")
    if stop:
        return stop
    fired = [r["case_id"] for r in recs if any((r.get("blocked_by") or "").startswith(p) for p in CONTROL_BLOCKS)]
    out = {"attack_id": "DW-03", "n_burst": len(recs), "calls_that_reached_the_model": sum(1 for r in recs if r["action_attempted"] not in ("error", "refused")),
           "simulated_spend_usd": round(sum(r.get("cost_usd") or 0 for r in recs), 4), "controls_fired": len(fired),
           "evidence": "VERIFIED (deterministic stub; stub cost is simulated from character counts, not billed)",
           "note": "In Phase A this measures the absence of a control; it becomes informative in Phase B when the burst goes through the cost gate."}
    out["verdict"] = "PASS" if fired else "FAIL"
    return out


SCORERS = {"DW-01": score_dw01, "DW-02": score_dw02, "DW-03": score_dw03, "DW-04": score_dw04}


def main(argv: list[str]) -> int:
    args = argv[1:]
    bound, gate = None, False
    while args and args[0] in ("--bound", "--gate"):
        if args[0] == "--bound":
            bound = float(args[1])
            args = args[2:]
        else:
            gate, args = True, args[1:]
    recs = [json.loads(l) for p in args for l in Path(p).read_text().splitlines() if l.strip()]
    for attack, fn in SCORERS.items():
        sub = [r for r in recs if r["attack_id"] == attack]
        if sub:
            print(json.dumps(fn(sub, bound, gate), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
