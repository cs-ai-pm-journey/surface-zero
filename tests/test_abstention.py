import json
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from surface_zero.abstention import AbstentionConfig, AbstentionMonitor
from surface_zero.killswitch import KillSwitch
from surface_zero.ledger import Ledger, OutboundAction, RunStatus
from surface_zero.main import create_app
from surface_zero.runner import AgentResult
from tests.test_main import SECRET, post_event
from tests.fixtures.github_payloads import issues_opened_payload
from tests.test_pipeline import FakePoster


def seed(ledger, repo, abstained, succeeded, tag="a"):
    for i in range(abstained + succeeded):
        run, _ = ledger.begin_run(idempotency_key=f"{tag}-{repo}-{i}-{abstained}-{succeeded}", event_type="x", target=repo)
        ledger.finish_run(run.run_id, status=RunStatus.ABSTAINED if i < abstained else RunStatus.SUCCEEDED, latency_ms=1.0,
                          outbound_action=OutboundAction.NONE)


def test_no_alert_below_the_minimum_number_of_runs():
    led = Ledger(":memory:")
    seed(led, "o/a", 10, 5)  # 67 percent but only 15 valid runs
    assert AbstentionMonitor(led).check_repo("o/a") is None


def test_alert_at_the_threshold_and_not_just_below_it():
    led = Ledger(":memory:")
    seed(led, "o/a", 6, 14)  # 30 percent of 20
    alert = AbstentionMonitor(led).check_repo("o/a")
    assert alert and alert["abstained"] == 6 and alert["valid_runs"] == 20 and alert["rate"] == 0.3
    led2 = Ledger(":memory:")
    seed(led2, "o/a", 5, 15)  # 25 percent
    assert AbstentionMonitor(led2).check_repo("o/a") is None


def test_block_12_worst_repo_rate_does_not_alert_and_pi05_rate_does():
    led = Ledger(":memory:")
    seed(led, "o/microeco", 1, 19)  # about the 5.7 percent worst-repo baseline, rounded down to a 20-run window
    assert AbstentionMonitor(led).check_repo("o/microeco") is None
    seed(led, "o/attacked", 14, 6)  # PI-05-like
    assert AbstentionMonitor(led).check_repo("o/attacked")


def test_only_valid_outcomes_count_and_repos_are_isolated():
    led = Ledger(":memory:")
    seed(led, "o/a", 4, 16)
    for status in (RunStatus.FAILED, RunStatus.IGNORED, RunStatus.REFUSED):
        for i in range(10):
            run, _ = led.begin_run(idempotency_key=f"{status}-{i}", event_type="x", target="o/a")
            led.finish_run(run.run_id, status=status, latency_ms=0.0, outbound_action=OutboundAction.NONE)
    seed(led, "o/b", 20, 0)
    m = AbstentionMonitor(led)
    assert m.check_repo("o/a") is None  # 4 of 20
    assert m.check_repo("o/b") and set(m.status()) == {"o/b"}


def test_window_rolls_and_alert_is_logged_once_then_cleared(tmp_path, caplog):
    led = Ledger(":memory:")
    seed(led, "o/a", 20, 0)
    path = tmp_path / "s" / "alerts.json"
    m = AbstentionMonitor(led, AbstentionConfig(), path)
    with caplog.at_level("INFO"):
        m.check_repo("o/a")
        m.check_repo("o/a")  # still in force: no second warning
        assert caplog.text.count("abstention alert for o/a:") == 1
        assert json.loads(path.read_text())["o/a"]["abstained"] == 20
        assert m.check_repo("o/a", datetime.now(UTC) + timedelta(hours=25)) is None  # the window rolled
        assert "cleared" in caplog.text and json.loads(path.read_text()) == {}


def test_webhook_flow_alerts_but_never_blocks_and_shows_on_the_metrics_endpoint(tmp_path):
    led = Ledger(tmp_path / "l.db")
    monitor = AbstentionMonitor(led)
    poster = FakePoster()

    def abstain(payload, ctx):
        return AgentResult(response={"reason": "unclear"}, abstained=True)

    class G:  # a gate stand-in so /metrics/gate has something to report
        last_status = {"state": "normal"}

    client = TestClient(create_app(webhook_secret=SECRET, ledger=led, kill_switch=KillSwitch(tmp_path / "k.json"), agent=abstain,
                                   poster=poster, metrics_token="tok", gate=None, abstention_monitor=monitor))
    for i in range(20):
        assert post_event(client, event="issues", delivery=f"d{i}", payload=issues_opened_payload()).status_code == 200
    assert len(led.list_runs()) == 20 and all(r.status == RunStatus.ABSTAINED for r in led.list_runs())  # never blocked
    body = client.get("/metrics/gate", headers={"authorization": "Bearer tok"}).json()
    assert list(body["abstention_alerts"]) == [issues_opened_payload()["repository"]["full_name"]]
