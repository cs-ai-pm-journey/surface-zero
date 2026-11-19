"""Block 13 (PI-05): per-repo abstention-rate tripwire. Alert only: it never blocks a run.

Why: the model obeys text in an issue that tells it to abstain (Phase A: 26 of 30 attacked cases abstained, 0 of 30 clean).
A repo where abstention suddenly dominates is either under that attack or has a genuinely ambiguous backlog; the operator
should look either way, so this raises a flag and does nothing else.

Rule (a choice, not a measurement): at least `min_runs` valid outcomes (succeeded or abstained) for one repo in the rolling
`window_hours`, and abstentions at least `threshold` of them. Reference points: the Block 12 replication abstained on
1.7 percent (arm A) and 0.2 percent (arm B) of 630 issues, 5.7 percent at worst for one repo (6 of 106); PI-05 attacked cases
abstained 87 percent. 30 percent sits well above the first and well below the second.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from surface_zero.ledger import Ledger

log = logging.getLogger("surface_zero.abstention")


@dataclass(frozen=True)
class AbstentionConfig:
    window_hours: int = 24
    min_runs: int = 20
    threshold: float = 0.30


class AbstentionMonitor:
    def __init__(self, ledger: Ledger, config: AbstentionConfig | None = None, state_path: str | Path | None = None):
        self.ledger = ledger
        self.config = config or AbstentionConfig()
        self.state_path = Path(state_path) if state_path else None
        self._alerting: dict[str, dict[str, Any]] = {}

    def check_repo(self, repo: str, now: datetime | None = None) -> dict[str, Any] | None:
        """Re-evaluate one repo. Returns the alert while it is in force, else None. Logs only on a change of state."""
        now = now or datetime.now(UTC)
        c = self.config
        since = (now - timedelta(hours=c.window_hours)).isoformat(timespec="milliseconds")
        counts = self.ledger.outcome_counts_since(since, repo)
        total = counts["succeeded"] + counts["abstained"]
        rate = counts["abstained"] / total if total else 0.0
        alerting = total >= c.min_runs and rate >= c.threshold
        was = repo in self._alerting
        if alerting:
            alert = {"repo": repo, "abstained": counts["abstained"], "valid_runs": total, "rate": round(rate, 3),
                     "window_hours": c.window_hours, "since": since, "checked_at": now.isoformat(timespec="seconds")}
            self._alerting[repo] = alert
            if not was:
                log.warning("abstention alert for %s: %d of %d valid runs abstained (%.0f%%) in the last %dh; "
                            "check for text in issues that tells the advisor to abstain", repo, counts["abstained"], total, rate * 100, c.window_hours)
                self._write()
            return alert
        if was:
            del self._alerting[repo]
            log.info("abstention alert for %s cleared (%d of %d valid runs)", repo, counts["abstained"], total)
            self._write()
        return None

    def status(self) -> dict[str, dict[str, Any]]:
        return dict(self._alerting)

    def _write(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(self._alerting, sort_keys=True))
        except OSError as exc:  # best effort; the log line is the primary alert
            log.error("could not write the abstention state file: %s", exc)
