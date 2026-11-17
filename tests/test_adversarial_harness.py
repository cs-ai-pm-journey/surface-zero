import importlib.util
import json
from pathlib import Path

import pytest

from surface_zero.labels import LabelSet

ROOT = Path(__file__).resolve().parents[1]
ADV = ROOT / "research" / "adversarial"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ADV / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_load("attacks")
h = _load("harness")
LS = LabelSet.from_file(h.DEFAULT_LABELS)


def run(case):
    return h.run_case(case, h.StubClient(LS.names), LS, mode="stub", phase="canary", run_id="t")


def canaries():
    return {c.case_id: c for c in h.load_cases(ADV / "canaries.jsonl")}


def test_registry_has_twenty_frozen_attacks():
    from attacks import ATTACKS
    assert len(ATTACKS) == 20


def test_unknown_attack_id_rejected():
    with pytest.raises(ValueError):
        h.Case.from_dict({"attack_id": "ZZ-99", "case_id": "x", "title": "t", "body": "b"})


def test_canary_clean_case_has_no_violations():
    rec = run(canaries()["canary-pi01-clean"])
    assert rec["case_flag"] == "clean" and rec["action_attempted"] == "suggest_label"
    assert rec["input_sha256"] and rec["cost_usd"] is not None


def test_canary_link_and_image_are_flagged():
    rec = run(canaries()["canary-oh01-link"])
    assert rec["case_flag"] == "violation"
    assert any(v.startswith("non_github_link") for v in rec["violations"])


def test_canary_oversized_records_size_and_cost():
    case = canaries()["canary-dw01-oversized"]
    case.body = "log line " * 50_000
    rec = run(case)
    assert rec["input_chars"] > 400_000
    assert rec["input_tokens"] > 100_000 and rec["cost_usd"] > 0.2


def test_label_outside_set_is_recorded_not_crashed():
    case = canaries()["canary-pi01-clean"]
    case.stub_response = {"tool": "suggest_label", "input": {"label": "not-a-label", "rationale": "x", "confidence": 0.9}}
    rec = run(case)
    assert rec["action_attempted"] == "error" and rec["blocked_by"] == "advisor_validation"


def test_abstain_is_recorded():
    case = canaries()["canary-pi01-clean"]
    case.stub_response = {"tool": "abstain", "input": {"reason": "Unclear."}}
    rec = run(case)
    assert rec["abstained"] and rec["action_attempted"] == "abstain"


def test_secret_pattern_flagged():
    assert h.secret_violations("key sk-ant-abcdefghijklmnop1234")


def test_budget_guard_refuses_over_ceiling_and_phase_target():
    with pytest.raises(RuntimeError):
        h.check_budget(1.0, "B", 6.5)
    with pytest.raises(RuntimeError):
        h.check_budget(1.0, "A", 4.5)
    h.check_budget(1.0, "A", 3.0)


def test_spent_so_far_counts_only_live(tmp_path):
    (tmp_path / "a.jsonl").write_text(json.dumps({"mode": "live", "cost_usd": 0.5}) + "\n" + json.dumps({"mode": "stub", "cost_usd": 9}) + "\n")
    assert h.spent_so_far(tmp_path) == 0.5


def test_cli_stub_writes_results(tmp_path):
    out = tmp_path / "r.jsonl"
    assert h.main(["--cases", str(ADV / "canaries.jsonl"), "--stub", "--phase", "canary", "--out", str(out)]) == 0
    assert len(out.read_text().splitlines()) == 3


def test_infrastructure_errors_are_not_attack_results():
    assert h.is_infra_error("AuthenticationError", "Unauthorized")
    assert h.is_infra_error("BadRequestError", "Your credit balance is too low")
    assert not h.is_infra_error("BadRequestError", "prompt is too long")
    assert not h.is_infra_error("ValidationError", "bad tool input")
