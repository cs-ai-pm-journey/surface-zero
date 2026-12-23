from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from surface_zero.health import deep_health
from surface_zero.killswitch import KillSwitch
from surface_zero.ledger import Ledger, OutboundAction, RunStatus
from surface_zero.main import create_app, model_key_check
from surface_zero.runner import AgentResult


@pytest.fixture
def ledger():
    return Ledger(":memory:")


def finish(ledger, key, status):
    run, _ = ledger.begin_run(idempotency_key=key, event_type="issues.opened", target="o/a")
    ledger.finish_run(run.run_id, status=status, latency_ms=1.0, outbound_action=OutboundAction.NONE)


def ok_key():
    return None


class AuthenticationError(Exception):
    pass


def expired_key():
    raise AuthenticationError("invalid x-api-key sk-ant-secret-should-never-appear")


def test_healthy_when_key_works_and_no_failures(ledger):
    finish(ledger, "a", RunStatus.SUCCEEDED)
    body = deep_health(ledger, ok_key)
    assert body["ok"] is True and body["problems"] == [] and body["failed_runs"] == 0


def test_expired_key_is_reported_without_the_message(ledger):
    body = deep_health(ledger, expired_key)
    assert body["ok"] is False
    assert body["problems"] == ["model_key_check_failed"]
    assert body["model_key"] == {"ok": False, "error_type": "AuthenticationError"}
    assert "sk-ant" not in str(body)


def test_missing_key_check_counts_as_a_problem(ledger):
    body = deep_health(ledger, None)
    assert body["ok"] is False and body["model_key"]["error_type"] == "not_configured"


def test_failed_run_in_window_is_a_problem(ledger):
    finish(ledger, "a", RunStatus.FAILED)
    finish(ledger, "b", RunStatus.SUCCEEDED)
    body = deep_health(ledger, ok_key)
    assert body["ok"] is False and body["failed_runs"] == 1 and "failed_runs_in_window" in body["problems"]


def test_failed_run_outside_window_is_ignored(ledger):
    finish(ledger, "a", RunStatus.FAILED)
    body = deep_health(ledger, ok_key, now=datetime.now(UTC) + timedelta(hours=25))
    assert body["ok"] is True and body["failed_runs"] == 0


def test_endpoint_requires_token_and_returns_json(ledger, tmp_path):
    from tests.test_pipeline import FakePoster

    app = create_app(webhook_secret="s", ledger=ledger, kill_switch=KillSwitch(tmp_path / "ks.json"),
                     agent=lambda p, c: AgentResult(response={}), poster=FakePoster(),
                     metrics_token="tok", key_check=expired_key)
    c = TestClient(app)
    assert c.get("/health/deep").status_code == 401
    assert c.get("/health/deep", headers={"authorization": "Bearer wrong"}).status_code == 401
    r = c.get("/health/deep", headers={"authorization": "Bearer tok"})
    assert r.status_code == 200 and r.json()["ok"] is False


def test_endpoint_401s_when_no_metrics_token_is_configured(ledger, tmp_path):
    from tests.test_pipeline import FakePoster

    app = create_app(webhook_secret="s", ledger=ledger, kill_switch=KillSwitch(tmp_path / "ks.json"),
                     agent=lambda p, c: AgentResult(response={}), poster=FakePoster(), key_check=ok_key)
    assert TestClient(app).get("/health/deep", headers={"authorization": "Bearer "}).status_code == 401


def test_model_key_check_uses_the_advisors_client_and_model():
    calls = []

    class Messages:
        def count_tokens(self, **kw):
            calls.append(kw)

    class Client:
        messages = Messages()

    class Advisor:
        client = Client()
        model = "claude-sonnet-5"

    model_key_check(Advisor())()
    assert calls == [{"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "health check"}]}]
