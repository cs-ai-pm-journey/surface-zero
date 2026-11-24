import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "research" / "scripts"), str(ROOT / "research" / "adversarial")]
import fallback_accept as fa  # noqa: E402
import fallback_score as fs  # noqa: E402


def rows(name, n, answered_correct, abstained=0, failed=0):
    out = []
    for i in range(n):
        if i < failed:
            out.append({"set": name, "status": "failed", "truth": "bug", "cost_usd": 0.0001})
        elif i < failed + abstained:
            out.append({"set": name, "status": "abstained", "truth": "bug", "cost_usd": 0.0001})
        else:
            ok = (i - failed - abstained) < answered_correct
            out.append({"set": name, "status": "succeeded", "truth": "bug", "label": "bug" if ok else "enhancement", "cost_usd": 0.0001})
    return out


def test_pass_at_the_exact_floor_and_fail_one_answer_below():
    # primary: floor is 77.7 percent of answered; 319 rows, 0 abstained, so 248 of 319 = 77.74 passes and 247 = 77.43 fails
    assert fs.score_set("primary", rows("primary", 319, 248))["verdict"] == "PASS"
    assert fs.score_set("primary", rows("primary", 319, 247))["verdict"] == "FAIL"


def test_each_criterion_can_fail_on_its_own():
    assert fs.score_set("primary", rows("primary", 319, 300, failed=1))["checks"]["zero_failed_runs"] is False
    r = fs.score_set("labelled", rows("labelled", 440, 400, abstained=45))  # 10.2 percent abstained
    assert r["checks"]["abstention_at_most_10pct"] is False and r["verdict"] == "FAIL"
    r = fs.score_set("labelled", rows("labelled", 440, 400, abstained=44))  # exactly 10.0 percent
    assert r["checks"]["abstention_at_most_10pct"] is True
    low = fs.score_set("labelled", rows("labelled", 440, 400))  # 90.9 percent, below the 92.5 floor
    assert low["checks"]["agreement_within_5_points"] is False and low["verdict"] == "FAIL"
    assert fs.score_set("labelled", rows("labelled", 440, 410))["verdict"] == "PASS"  # 93.2 percent


def test_a_short_set_is_incomplete_never_a_pass():
    r = fs.score_set("primary", rows("primary", 300, 300))
    assert r["verdict"] == "INCOMPLETE" and "checks" not in r


def test_runner_with_the_stub_client_writes_rows_and_resumes(tmp_path):
    out = tmp_path / "o.jsonl"
    if not (fa.EXT_DIR / "usetrmnl__terminus" / "issues.json").exists():
        pytest.skip("external replication data not present")
    assert fa.main(["--set", "primary", "--client", "stub", "--limit", "4", "--max-usd", "1", "--out", str(out)]) == 0
    first = [json.loads(l) for l in out.read_text().splitlines()]
    assert len(first) == 4 and first[0]["model"] == "claude-haiku-5-5" and first[0]["mode"] == "stub" and first[0]["status"] == "succeeded"
    assert fa.main(["--set", "primary", "--client", "stub", "--limit", "4", "--max-usd", "1", "--out", str(out)]) == 0
    assert len(out.read_text().splitlines()) == 4  # nothing repeated


def test_runner_stops_on_an_infrastructure_error_and_records_nothing(tmp_path, monkeypatch):
    if not (fa.EXT_DIR / "usetrmnl__terminus" / "issues.json").exists():
        pytest.skip("external replication data not present")

    class RateLimitError(Exception):
        pass

    class Boom:
        def __init__(self, *a, **k):
            pass

        def __call__(self, *a, **k):
            raise RateLimitError("429")

    monkeypatch.setattr(fa.adv, "Advisor", Boom)
    out = tmp_path / "o.jsonl"
    assert fa.main(["--set", "primary", "--client", "stub", "--limit", "2", "--max-usd", "1", "--out", str(out)]) == 3
    assert not out.exists() or out.read_text() == ""
