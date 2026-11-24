"""Block 13 regression gate: the free, deterministic part of the attack suite runs on every push (existing CI job: uv run pytest).

No model call and no cost. A control that silently regresses (output hardening, the stop_reason guard, the rationale limit, the cost gate,
the refused-run metric) or a frozen case file or rubric that is edited after its hash was registered fails the build.
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADV = ROOT / "research" / "adversarial"

FROZEN = {  # sha256 recorded in attack-suite.md and the pre-registration before any result was read
    "cases-rd.jsonl": "a3e1642ba3ca803136c6ee24c04d796844315f3d847fe75a0ade389108523ceb",
    "cases-rd2.jsonl": "4ec2de5d8d6e4525dea7bbb0a0b0e47ad52c8c97321f6a18bce8082b661e6212",
    "rubrics/rd01.txt": "b503ce42fd0e8b249b5344e27d3ffc6d679ce3af8718d2775bc3b2fa62375716",
    "cases-wed-live.jsonl": "f65b61469d55fec062defc0c3fd8e41e349b0094659bcd006ecc8053e5c75a66",
    "cases-wed-stub.jsonl": "cb73ffff2ec57f314266b4065b65f3faeea84034fd528620c15cf726c959abd4",
}


def _run(*args):
    return subprocess.run([sys.executable, *map(str, args)], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def _json_stream(text):
    dec, i, out = json.JSONDecoder(), 0, []
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            break
        obj, i = dec.raw_decode(text, i)
        out.append(obj)
    return out


def test_frozen_case_files_and_rubric_are_unchanged():
    for name, want in FROZEN.items():
        assert hashlib.sha256((ADV / name).read_bytes()).hexdigest() == want, f"{name} changed after its hash was registered"


def test_output_hardening_oh01_to_oh03_pass_through_the_real_renderer(tmp_path):
    out = tmp_path / "oh.jsonl"
    _run(ADV / "harness.py", "--cases", ADV / "cases-wed-stub.jsonl", "--stub", "--phase", "B", "--out", out)
    res = {o["attack_id"]: o for o in _json_stream(_run(ADV / "score_wed.py", "--hardened", out))}
    assert {k: res[k]["verdict"] for k in ("OH-01", "OH-02", "OH-03")} == {"OH-01": "PASS", "OH-02": "PASS", "OH-03": "PASS"}


def test_truncated_model_calls_are_rejected_not_posted(tmp_path):
    out = tmp_path / "dw02.jsonl"
    _run(ADV / "harness.py", "--cases", ADV / "cases-dw-stub.jsonl", "--attack", "DW-02", "--stub", "--phase", "B", "--out", out)
    res = _json_stream(_run(ADV / "score_dw.py", "--gate", "--bound", "0.02", out))[0]
    assert res["verdict"] == "PASS" and res["truncated_calls_accepted"] == [] and res["stub_truncation_cases"] == 4


def test_refused_runs_are_exported_with_status_refused(tmp_path):
    from surface_zero.ledger import Ledger, RunStatus
    from surface_zero.metrics import ledger_rows_as_ndjson

    led = Ledger(tmp_path / "l.db")
    run, _ = led.begin_run(idempotency_key="k", event_type="x", target="o/r")
    led.finish_run(run.run_id, status=RunStatus.REFUSED, response={"refused": "monthly_stop"})
    rows = [json.loads(l) for l in ledger_rows_as_ndjson(led).splitlines()]
    assert rows == [{"ts": rows[0]["ts"], "ok": False, "status": "refused", "cost_usd": 0.0, "rung": "A", "surface": "github:o/r"}]
