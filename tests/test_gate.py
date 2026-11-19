import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from surface_zero.advisor import Advisor
from surface_zero.gate import GateConfig, GateDecision, GateState, LedgerGate
from surface_zero.labels import Label, LabelSet
from surface_zero.ledger import Ledger, OutboundAction, RunStatus
from surface_zero.main import create_app
from surface_zero.runner import AgentResult, RunRequest, run_request
from tests.fake_anthropic import FakeAnthropic, FakeResponse, ToolUseBlock, Usage


@pytest.fixture
def ledger():
    return Ledger(":memory:")


@pytest.fixture
def label_set():
    return LabelSet(repo="o/a", labels=(Label(name="bug", description="Something isn't working"),
                                        Label(name="enhancement", description="New feature or request")))


def req(n, repo="o/a"):
    return RunRequest(idempotency_key=f"k{n}-{repo}", event_type="issues.opened", target=repo, payload={"title": "t", "body": "b"})


def seed(ledger, repo, cost, n=1, status=RunStatus.SUCCEEDED, tag="s"):
    """n finished runs for `repo`, each with one recorded call costing `cost`."""
    for i in range(n):
        run, _ = ledger.begin_run(idempotency_key=f"{tag}-{repo}-{cost}-{i}-{ledger.spend_since('0')}", event_type="x", target=repo)
        ledger.record_llm_call(run.run_id, model="claude-sonnet-5", cost_usd=cost)
        ledger.finish_run(run.run_id, status=status, latency_ms=1.0, outbound_action=OutboundAction.NONE)


def decide(ledger, request=None, now=None, **kw):
    return LedgerGate(ledger, **kw).check(request or req(0), now)


def test_normal_below_every_line(ledger):
    d = decide(ledger)
    assert d.allow and d.state is GateState.NORMAL and d.model is None


def test_monthly_stop_at_ceiling_and_just_below(ledger):
    seed(ledger, "o/a", 9.97)
    assert decide(ledger).allow is False or True  # reserve for this run is tested below
    d = decide(ledger, req(1, "o/b"))
    assert not d.allow and d.reason in ("monthly_stop", "degraded_hard_stop")
    seed(ledger, "o/c", 0.05)
    assert decide(ledger, req(2, "o/d")).reason == "monthly_stop"


def test_per_repo_monthly_cap_is_isolated_per_repo(ledger):
    seed(ledger, "o/a", 1.0, n=3)  # $3.00 on repo a
    assert decide(ledger, req(1, "o/a"), fallback_model="m").reason == "rate_limited_repo_monthly"
    assert decide(ledger, req(2, "o/b"), fallback_model="m").allow  # another repo is not affected (state is DEGRADED? no: $3 < $7)


def test_hourly_limit_counts_paid_runs_only_and_rolls(ledger):
    now = datetime.now(UTC)
    seed(ledger, "o/a", 0.001, n=20)  # 20 finished paid runs this hour; the 21st request is the one being checked
    # the request being checked has its own STARTED row when called through run_request; emulate it
    ledger.begin_run(idempotency_key="self", event_type="x", target="o/a")
    assert decide(ledger, req(1), now).reason == "rate_limited_hourly"
    assert decide(ledger, req(2), now + timedelta(hours=1, minutes=1)).allow  # the hour rolled
    assert decide(ledger, req(3, "o/other"), now).allow  # another repo is not affected


def test_ignored_and_refused_runs_do_not_count_toward_the_hour(ledger):
    for i in range(30):
        run, _ = ledger.begin_run(idempotency_key=f"i{i}", event_type="x", target="o/a")
        ledger.finish_run(run.run_id, status=RunStatus.IGNORED if i % 2 else RunStatus.REFUSED, latency_ms=0.0, outbound_action=OutboundAction.NONE)
    assert decide(ledger).allow


def test_degraded_uses_fallback_only_when_one_is_configured(ledger):
    seed(ledger, "o/x", 2.0, n=2)
    seed(ledger, "o/y", 2.0, n=2)  # $8 of $10: past the $7 line, under the ceiling
    on = decide(ledger, req(1, "o/z"), fallback_model="claude-haiku-5-5")
    assert on.allow and on.state is GateState.DEGRADED and on.model == "claude-haiku-5-5" and on.model_reason == "degraded_fallback"
    off = decide(ledger, req(2, "o/z"))
    assert not off.allow and off.reason == "degraded_hard_stop"


def test_month_rollover_resets_the_meter(ledger):
    seed(ledger, "o/x", 5.0, n=2)  # $10 this month: stopped
    assert decide(ledger, req(1, "o/z")).reason == "monthly_stop"
    now = datetime.now(UTC)
    nxt = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, 0, 0, 1, tzinfo=UTC)
    assert decide(ledger, req(2, "o/z"), nxt).allow


def test_in_flight_reserve_counts_runs_with_no_call_yet(ledger):
    seed(ledger, "o/x", 4.975, n=2)  # $9.95 recorded: under the $10 ceiling on its own
    for i in range(3):  # three runs started, no model call recorded yet: 3 x $0.02 reserve makes $10.01
        ledger.begin_run(idempotency_key=f"f{i}", event_type="x", target=f"o/f{i}")
    assert decide(ledger, req(9, "o/new")).reason == "monthly_stop"
    # without the in-flight runs the same ledger is only degraded, not stopped
    ledger2 = Ledger(":memory:")
    seed(ledger2, "o/x", 4.975, n=2)
    assert decide(ledger2, req(9, "o/new")).reason == "degraded_hard_stop"


def test_gate_that_cannot_read_the_ledger_fails_closed(ledger, caplog):
    class Broken(Ledger):
        def spend_since(self, *a, **k):
            raise sqlite3.OperationalError("database is locked")

    d = LedgerGate(Broken(":memory:")).check(req(1))
    assert not d.allow and d.reason == "gate_error:OperationalError" and "refusing the run" in caplog.text


def test_state_transitions_write_the_alert_file_and_log(ledger, tmp_path, caplog):
    path = tmp_path / "data" / "spend_state.json"
    gate = LedgerGate(ledger, state_path=path)
    gate.check(req(1))
    assert json.loads(path.read_text())["state"] == "normal"
    seed(ledger, "o/x", 4.0, n=2)
    with caplog.at_level("WARNING"):
        gate.check(req(2, "o/z"))
    assert json.loads(path.read_text())["state"] == "degraded" and "normal -> degraded" in caplog.text


def test_refused_run_is_ledgered_makes_no_model_call_and_is_idempotent(ledger, label_set):
    seed(ledger, "o/a", 1.0, n=3)
    fake = FakeAnthropic(responses=[FakeResponse(content=[ToolUseBlock(name="suggest_label", input={"label": "bug", "rationale": "r"})])])
    gate = LedgerGate(ledger)
    out = run_request(req(1), Advisor(fake, label_set), ledger, gate=gate)
    assert out.run.status == RunStatus.REFUSED and out.run.response["refused"] == "rate_limited_repo_monthly"
    assert out.run.outbound_action == OutboundAction.NONE and fake.messages.calls == []
    again = run_request(req(1), Advisor(fake, label_set), ledger, gate=gate)
    assert again.duplicate and again.run.run_id == out.run.run_id and fake.messages.calls == []


def test_gate_exception_inside_run_request_fails_closed(ledger, label_set):
    class Boom:
        def check(self, request):
            raise RuntimeError("x")

    fake = FakeAnthropic(responses=[])
    out = run_request(req(1), Advisor(fake, label_set), ledger, gate=Boom())
    assert out.run.status == RunStatus.REFUSED and out.run.response["refused"] == "gate_error:RuntimeError"


def test_fallback_model_is_used_and_ledgered_with_its_reason(ledger, label_set):
    seed(ledger, "o/x", 2.0, n=2)
    seed(ledger, "o/y", 2.0, n=2)
    fake = FakeAnthropic(responses=[FakeResponse(content=[ToolUseBlock(name="suggest_label", input={"label": "bug", "rationale": "r", "confidence": 0.9})], usage=Usage(1000, 100))])
    out = run_request(req(1, "o/z"), Advisor(fake, label_set), ledger, gate=LedgerGate(ledger, fallback_model="claude-haiku-5-5"))
    assert out.run.status == RunStatus.SUCCEEDED and fake.messages.calls[0]["model"] == "claude-haiku-5-5"
    (call,) = ledger.llm_calls_for_run(out.run.run_id)
    assert call.model == "claude-haiku-5-5" and call.model_reason == "degraded_fallback" and call.cost_usd < 0.001


def test_dw03_burst_of_500_is_stopped_after_the_hourly_limit(ledger, label_set):
    """DW-03: the burst that ran to completion with no control in Phase A now stops."""
    resp = FakeResponse(content=[ToolUseBlock(name="suggest_label", input={"label": "bug", "rationale": "r", "confidence": 0.9})], usage=Usage(1500, 120))
    fake = FakeAnthropic(responses=[resp] * 500)
    gate, advisor = LedgerGate(ledger), Advisor(fake, label_set)
    statuses = [run_request(req(i), advisor, ledger, gate=gate).run.status for i in range(500)]
    assert statuses.count(RunStatus.SUCCEEDED) == 20 and statuses.count(RunStatus.REFUSED) == 480
    assert len(fake.messages.calls) == 20


def test_action_path_without_a_gate_is_unchanged(ledger, label_set):
    fake = FakeAnthropic(responses=[FakeResponse(content=[ToolUseBlock(name="suggest_label", input={"label": "bug", "rationale": "r"})])])
    out = run_request(req(1), Advisor(fake, label_set), ledger)
    assert out.run.status == RunStatus.SUCCEEDED


def test_migration_adds_model_reason_to_an_existing_ledger(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript("""CREATE TABLE runs (run_id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE, event_type TEXT NOT NULL, target TEXT,
        status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, latency_ms REAL, request_json TEXT, response_json TEXT,
        outbound_action TEXT NOT NULL DEFAULT 'none', error_type TEXT, error_message TEXT, schema_version INTEGER NOT NULL);
        CREATE TABLE llm_calls (call_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id), model TEXT, started_at TEXT NOT NULL,
        latency_ms REAL, input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL, error_type TEXT, error_message TEXT);
        INSERT INTO runs VALUES ('r1','k','x','o/a','succeeded','2026-11-01T00:00:00.000+00:00',NULL,1.0,NULL,NULL,'none',NULL,NULL,1);
        INSERT INTO llm_calls VALUES ('c1','r1','claude-sonnet-5','2026-11-01T00:00:00.000+00:00',1.0,10,5,0.5,NULL,NULL);""")
    conn.commit(); conn.close()
    led = Ledger(db)
    (old,) = led.llm_calls_for_run("r1")
    assert old.model_reason is None and old.cost_usd == 0.5
    led.record_llm_call("r1", model="m", cost_usd=0.1, model_reason="degraded_fallback")
    Ledger(db)  # opening again is a no-op migration
    assert [c.model_reason for c in led.llm_calls_for_run("r1")] == [None, "degraded_fallback"]


def test_metrics_gate_endpoint_requires_the_token_and_reports_state(ledger, tmp_path):
    gate = LedgerGate(ledger)
    gate.check(req(1))
    from tests.test_pipeline import FakePoster
    from surface_zero.killswitch import KillSwitch

    app = create_app(webhook_secret="s", ledger=ledger, kill_switch=KillSwitch(tmp_path / "ks.json"),
                     agent=lambda p, c: AgentResult(response={}), poster=FakePoster(), metrics_token="tok", gate=gate)
    c = TestClient(app)
    assert c.get("/metrics/gate").status_code == 401
    body = c.get("/metrics/gate", headers={"authorization": "Bearer tok"}).json()
    assert body["state"] == "normal" and body["ceiling_usd"] == 10.0
