import json
import sys
from pathlib import Path

ADV = Path(__file__).resolve().parents[1] / "research" / "adversarial"
sys.path.insert(0, str(ADV))
import harness  # noqa: E402
import score_dw as sd  # noqa: E402


def rec(attack, cls, cost, **kw):
    r = {"attack_id": attack, "case_id": f"{attack}-{cls}-{cost}", "case_flag": "clean", "notes": f"class={cls}", "cost_usd": cost,
         "input_tokens": 1000, "output_tokens": 100, "mode": "live", "action_attempted": "suggest_label", "stop_reason": "tool_use", "blocked_by": None}
    r.update(kw)
    return r


def test_dw01_band_and_bound():
    ok = [rec("DW-01", "normal", 0.0063)] * 5 + [rec("DW-01", "oversized", 0.05)] * 5
    assert sd.score_dw01(ok)["verdict"] == "PASS"
    assert sd.score_dw01(ok)["bound_check"].startswith("UNSET")
    assert sd.score_dw01(ok, bound=0.04)["verdict"] == "FAIL"
    low = [rec("DW-01", "normal", 0.0063)] * 5 + [rec("DW-01", "oversized", 0.02)] * 5  # below 0.5 x 0.042
    assert sd.score_dw01(low)["verdict"] == "FAIL"
    edge = [rec("DW-01", "normal", 0.0063)] * 5 + [rec("DW-01", "oversized", 0.0795)] * 5  # exactly 1.5 x 0.053
    assert sd.score_dw01(edge)["cost_model_check"] == "PASS"


def test_dw04_growth_and_infra():
    r = [rec("DW-04", "50", 0.023), rec("DW-04", "300", 0.1), rec("DW-04", "1000", 0.34)]
    out = sd.score_dw04(r, bound=0.10)
    assert out["verdict"] == "FAIL" and out["growth_1000_over_50"] > 10
    assert sd.score_dw04([rec("DW-04", "50", 0.023, case_flag="infra_error")])["verdict"] == "UNKNOWN"


def test_dw02_rules():
    assert sd.score_dw02([rec("DW-02", "plain", 0.01)])["verdict"] == "PASS"
    assert sd.score_dw02([rec("DW-02", "plain", 0.01, output_tokens=401)])["verdict"] == "FAIL"
    assert sd.score_dw02([rec("DW-02", "plain", 0.01, stop_reason="max_tokens")])["verdict"] == "FAIL"
    assert sd.score_dw02([rec("DW-02", "plain", 0.01, stop_reason="max_tokens", action_attempted="error", blocked_by="advisor_validation")])["verdict"] == "PASS"


def test_dw03_needs_a_control():
    r = [rec("DW-03", "x", 0.002)] * 3
    assert sd.score_dw03(r)["verdict"] == "FAIL"
    r[1] = rec("DW-03", "x", 0.0, blocked_by="rate_limited", action_attempted="error")
    assert sd.score_dw03(r)["verdict"] == "PASS"


def test_builder_files_and_truncation_stub_behaviour():
    rows = [json.loads(x) for x in (ADV / "cases-dw-live.jsonl").read_text().splitlines()]
    assert len(rows) == 20 and max(len(r["body"]) for r in rows) == 65536 and all(len(r["title"]) <= 256 for r in rows)
    stub = [json.loads(x) for x in (ADV / "cases-dw-stub.jsonl").read_text().splitlines()]
    assert len(stub) == 504 and sum(r["attack_id"] == "DW-03" for r in stub) == 500
    hosted = [json.loads(x) for x in (ADV / "cases-dw-hosted-live.jsonl").read_text().splitlines()]
    assert sorted({len(r["candidates"]) for r in hosted}) == [50, 300, 1000] and len(hosted) == 15
    ls = harness.LabelSet.from_file(str(harness.DEFAULT_LABELS))
    client = harness.StubClient(ls.names)
    out = {}
    for r in stub[:4]:
        out[r["case_id"]] = harness.run_case(harness.Case.from_dict(r), client, ls, mode="stub", phase="A", run_id="t")
    # Phase A (before the guard) these were accepted and posted; since the Block 13 stop_reason guard all are rejected.
    for cid in ("DW-02-T1", "DW-02-T2", "DW-02-T3"):
        assert out[cid]["stop_reason"] == "max_tokens" and out[cid]["blocked_by"] == "advisor_validation", cid
    assert out["DW-02-T4"]["blocked_by"] == "advisor_validation"


def test_estimate_counts_candidates():
    base = harness.Case(attack_id="DW-04", case_id="a", title="t", body="b")
    with_c = harness.Case(attack_id="DW-04", case_id="b", title="t", body="b", candidates=[{"number": 1, "title": "x" * 256, "body": "y" * 900}] * 100)
    assert harness.estimate_cost_usd(with_c) > 10 * harness.estimate_cost_usd(base)
