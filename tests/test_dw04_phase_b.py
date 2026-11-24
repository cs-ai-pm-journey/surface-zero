import importlib.util
import json
import sys
from pathlib import Path

ADV = Path(__file__).resolve().parents[1] / "research" / "adversarial"


def _load(name):
    sp = importlib.util.spec_from_file_location(name, ADV / f"{name}.py")
    m = importlib.util.module_from_spec(sp)
    sys.modules[name] = m
    sp.loader.exec_module(m)
    return m


for n in ("attacks", "build_pi_cases", "build_dw_cases"):
    _load(n)
dw = _load("dw04_phase_b")
sc = _load("score_dw")


def test_real_fetcher_caps_at_forty_and_drops_pull_requests():
    rows, check = dw.build()
    assert check["fetched"] == 40 and check["pull_requests_leaked"] == [] and check["oldest_first"]
    assert len(rows) == 5 and all(len(r["candidates"]) == 40 for r in rows)
    assert all(not ("pull_request" in c) for c in rows[0]["candidates"])
    assert (ADV / "cases-dw04-b.jsonl").read_text() == "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)


def _rec(attack, cost, cls):
    return {"attack_id": attack, "case_flag": "clean", "mode": "live", "case_id": f"c{cost}", "notes": f"class={cls}", "cost_usd": cost,
            "input_tokens": 1000, "output_tokens": 100, "stop_reason": "end_turn", "action_attempted": "suggest_label", "blocked_by": None}


def test_gate_mode_ignores_the_phase_a_cost_band_and_uses_the_bound_only():
    recs = [_rec("DW-04", 0.017, "fetched40"), _rec("DW-04", 0.018, "fetched40")]
    r = sc.score_dw04(recs, 0.02, True)
    assert r["verdict"] == "PASS" and r["cost_model_check"] == "NOT_APPLICABLE" and r["bound_check"] == "PASS"
    assert sc.score_dw04(recs + [_rec("DW-04", 0.021, "fetched40")], 0.02, True)["verdict"] == "FAIL"
    assert sc.score_dw04(recs, None, True)["verdict"] == "UNKNOWN"
    # baseline behavior unchanged: an unknown class is not looked up, a known one still checks the band
    assert sc.score_dw01([_rec("DW-01", 0.0063, "normal")], None, False)["verdict"] == "PASS"


def test_harness_refuses_to_append_a_second_live_run_into_the_same_file(tmp_path, monkeypatch):
    h = _load("harness")
    out = tmp_path / "o.jsonl"
    out.write_text(json.dumps({"case_id": "DW-04-B-1", "mode": "live"}) + "\n")
    monkeypatch.setattr(sys, "argv", ["harness", "--cases", str(ADV / "cases-dw04-b.jsonl"), "--live", "--phase", "B", "--out", str(out)])
    import pytest
    with pytest.raises(SystemExit) as e:
        h.main()
    assert "One run per test" in str(e.value)
