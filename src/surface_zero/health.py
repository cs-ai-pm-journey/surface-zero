"""Deep health check for the hosted service (Block 14 close-out, added 2026-12-23).

Why it exists: on 2026-12-02 the service's Anthropic key had expired and every
run failed for an unknown number of days. Nothing alerted; the outage was found
only because the cost gate reported $0 spend. This check makes that failure
loud. A daily GitHub Actions job (.github/workflows/health.yml) calls
GET /health/deep and fails when `ok` is false, and GitHub emails the failure.

Two signals:
* model_key: a token-count request with the service's own key. Token counting
  does not bill, so the check costs nothing, but it fails with an
  authentication error when the key is expired, revoked or missing.
* failed_runs: runs that finished FAILED in the window. With almost no traffic
  this is usually 0; any failure means a real event was lost.

The response carries counts and exception class names only. Never an error
message, which could echo request details, and never any part of a key.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from surface_zero.ledger import Ledger

DEFAULT_WINDOW_HOURS = 24


def deep_health(
    ledger: Ledger,
    key_check: Callable[[], None] | None,
    *,
    now: datetime | None = None,
    window_hours: int = DEFAULT_WINDOW_HOURS,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    since = (now - timedelta(hours=window_hours)).isoformat(timespec="milliseconds")
    problems: list[str] = []

    if key_check is None:
        model_key: dict[str, Any] = {"ok": False, "error_type": "not_configured"}
    else:
        try:
            key_check()
            model_key = {"ok": True}
        except Exception as exc:  # noqa: BLE001 - any failure here is the signal
            model_key = {"ok": False, "error_type": type(exc).__name__}
    if not model_key["ok"]:
        problems.append("model_key_check_failed")

    try:
        failed = ledger.failed_runs_since(since)
    except Exception as exc:  # noqa: BLE001
        failed = None
        problems.append(f"ledger_unreadable:{type(exc).__name__}")
    if failed:
        problems.append("failed_runs_in_window")

    return {
        "ok": not problems,
        "problems": problems,
        "model_key": model_key,
        "failed_runs": failed,
        "window_hours": window_hours,
        "checked_at": now.isoformat(timespec="seconds"),
    }
