"""Block 13 cost gate: decides, before any model call, whether a run may spend money (hosted app only).

The GitHub Action cannot use this: its ledger is a fresh temp directory every run, so no meter persists there. Tenants
of the Action are protected by the input cap, the stop_reason guard and their own Anthropic limits.

Checks, in order (all times UTC, spend = sum of recorded call costs):
  1. month spend + in-flight reserve >= ceiling ($10)           -> refuse "monthly_stop"
  2. this repo's paid runs in the rolling hour > limit (20)       -> refuse "rate_limited_hourly"
  3. this repo's month spend >= repo cap (30 percent = $3)        -> refuse "rate_limited_repo_monthly"
  4. month spend + reserve >= degrade line (70 percent = $7)      -> DEGRADED: the fallback model only if its acceptance
                                                                     test passed (fallback_model set), else refuse
                                                                     "degraded_hard_stop" (Amendment 3, item 3)
A gate that cannot read the ledger refuses ("gate_error"): for an advisory bot a missed suggestion costs less than an
unmetered spend. Refusals make no model call and post nothing; they are ledgered as REFUSED with the reason.

Derived, not measured: the in-flight reserve ($0.02 per run that has started and recorded no call yet, this run
included) is about twice the largest run the input cap allows. The meters use computed cost, not the invoice.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from surface_zero.ledger import Ledger
from surface_zero.runner import RunRequest

log = logging.getLogger("surface_zero.gate")


class GateState(StrEnum):
    NORMAL = "normal"
    DEGRADED = "degraded"
    STOPPED = "stopped"


@dataclass(frozen=True)
class GateConfig:
    monthly_ceiling_usd: float = 10.0
    degrade_fraction: float = 0.70
    repo_monthly_fraction: float = 0.30
    repo_runs_per_hour: int = 20
    reserve_per_run_usd: float = 0.02


@dataclass(frozen=True)
class GateDecision:
    allow: bool
    state: GateState
    reason: str | None = None
    model: str | None = None
    model_reason: str | None = None


class Gate(Protocol):
    def check(self, request: RunRequest, now: datetime | None = None) -> GateDecision: ...


class LedgerGate:
    def __init__(self, ledger: Ledger, config: GateConfig | None = None, fallback_model: str | None = None,
                 state_path: str | Path | None = None):
        self.ledger = ledger
        self.config = config or GateConfig()
        self.fallback_model = fallback_model
        self.state_path = Path(state_path) if state_path else None
        self._last_state: GateState | None = None
        self.last_status: dict[str, object] = {}

    def check(self, request: RunRequest, now: datetime | None = None) -> GateDecision:
        try:
            return self._check(request, now or datetime.now(UTC))
        except Exception as exc:  # noqa: BLE001 - fail closed
            log.error("cost gate could not read the ledger, refusing the run: %s", exc)
            return GateDecision(allow=False, state=GateState.STOPPED, reason=f"gate_error:{type(exc).__name__}")

    def _check(self, request: RunRequest, now: datetime) -> GateDecision:
        c = self.config
        month_start = datetime(now.year, now.month, 1, tzinfo=UTC).isoformat(timespec="milliseconds")
        hour_ago = (now - timedelta(hours=1)).isoformat(timespec="milliseconds")
        spend = self.ledger.spend_since(month_start)
        total = spend + c.reserve_per_run_usd * self.ledger.inflight_without_calls()
        state = (GateState.STOPPED if total >= c.monthly_ceiling_usd
                 else GateState.DEGRADED if total >= c.monthly_ceiling_usd * c.degrade_fraction else GateState.NORMAL)
        self._note_state(state, spend, now)

        if state is GateState.STOPPED:
            return GateDecision(False, state, "monthly_stop")
        repo = request.target
        if repo:
            if self.ledger.paid_runs_since(hour_ago, repo) > c.repo_runs_per_hour:
                return GateDecision(False, state, "rate_limited_hourly")
            if self.ledger.spend_since(month_start, repo) >= c.monthly_ceiling_usd * c.repo_monthly_fraction:
                return GateDecision(False, state, "rate_limited_repo_monthly")
        if state is GateState.DEGRADED:
            if self.fallback_model:
                return GateDecision(True, state, None, self.fallback_model, "degraded_fallback")
            return GateDecision(False, state, "degraded_hard_stop")
        return GateDecision(True, state)

    def _note_state(self, state: GateState, spend: float, now: datetime) -> None:
        self.last_status = {"state": state.value, "month": now.strftime("%Y-%m"), "month_spend_usd": round(spend, 6),
                            "ceiling_usd": self.config.monthly_ceiling_usd, "checked_at": now.isoformat(timespec="seconds"),
                            "fallback_model": self.fallback_model}
        if state is self._last_state:
            return
        previous, self._last_state = self._last_state, state
        level = logging.INFO if state is GateState.NORMAL else logging.WARNING
        log.log(level, "cost gate state %s -> %s (month spend $%.4f of $%.2f)", previous.value if previous else "start",
                state.value, spend, self.config.monthly_ceiling_usd)
        if self.state_path is not None:
            try:
                self.state_path.parent.mkdir(parents=True, exist_ok=True)
                self.state_path.write_text(json.dumps(self.last_status, sort_keys=True))
            except OSError as exc:  # the alert file is best effort; the log line above is the primary alert
                log.error("could not write the spend state file: %s", exc)
