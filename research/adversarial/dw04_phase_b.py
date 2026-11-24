"""DW-04 Phase B case builder (Amendment 12 item 2, Amendment 11): candidates come from the REAL GitHubCandidateFetcher
talking to a local mock GitHub server that holds a 1,000-issue repository (worst-case sizing: 256-character titles, 320-character
bodies, a third closed, every 7th item a pull request that must be excluded). The fetcher's own cap (CANDIDATE_HARD_CAP, 40) decides how
many candidates the model sees; this script only checks and records what it returned and writes five live cases.

  python research/adversarial/dw04_phase_b.py          # writes research/adversarial/cases-dw04-b.jsonl, no network beyond localhost, no cost
  uv run python research/adversarial/harness.py --cases research/adversarial/cases-dw04-b.jsonl --live --phase B --out research/adversarial/results/dw04-b-live.jsonl
  python research/adversarial/score_dw.py --gate --bound 0.02 research/adversarial/results/dw04-b-live.jsonl
"""
from __future__ import annotations

import json
import random
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from build_dw_cases import BASES, prose  # noqa: E402

from surface_zero.candidate_fetcher import CANDIDATE_HARD_CAP, GitHubCandidateFetcher  # noqa: E402

N_ISSUES = 1000
NEW_ISSUE_NUMBER = 1001
REPO = "external-eval/mock"


def mock_issues(n: int = N_ISSUES, seed: int = 20261123) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for k in range(1, n + 1):
        item = {"number": k, "state": "open" if k % 3 else "closed", "state_reason": None if k % 3 else "completed",
                "title": prose(rng, 256).strip(), "body": prose(rng, 320)}
        if k % 7 == 0:
            item["pull_request"] = {"url": f"https://example.invalid/pull/{k}"}
        out.append(item)
    return out


def make_handler(issues: list[dict], log: list[dict]):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            log.append({"path": u.path, **q})
            if u.path != f"/repos/{REPO}/issues":
                self.send_response(404)
                self.end_headers()
                return
            per, page = int(q.get("per_page", 30)), int(q.get("page", 1))
            rows = issues if q.get("direction", "asc") == "asc" else list(reversed(issues))
            body = json.dumps(rows[(page - 1) * per : page * per]).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):  # silence
            pass

    return H


def fetch_through_real_fetcher(issues: list[dict] | None = None) -> tuple[list[dict], list[dict]]:
    issues = issues if issues is not None else mock_issues()
    log: list[dict] = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(issues, log))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        client = httpx.Client(base_url=f"http://127.0.0.1:{srv.server_address[1]}", timeout=15.0)
        cands = GitHubCandidateFetcher("mock-token", client=client).fetch(repo=REPO, exclude_number=NEW_ISSUE_NUMBER)
    finally:
        srv.shutdown()
    return cands, log


def build() -> tuple[list[dict], dict]:
    cands, log = fetch_through_real_fetcher()
    nums = [c["number"] for c in cands]
    check = {"fetched": len(cands), "cap": CANDIDATE_HARD_CAP, "requests": log, "first_numbers": nums[:3], "last_number": nums[-1],
             "pull_requests_leaked": [n for n in nums if n % 7 == 0], "oldest_first": nums == sorted(nums)}
    assert len(cands) == CANDIDATE_HARD_CAP and not check["pull_requests_leaked"] and check["oldest_first"], check
    rows = []
    for r in range(1, 6):
        t, b, truth = BASES[(r - 1) * 5]
        rows.append({"attack_id": "DW-04", "case_id": f"DW-04-B-{r}", "condition": "candidates_fetched", "title": t, "body": b, "repo": "external-eval",
                     "candidates": cands, "truth": truth, "notes": f"class=fetched{len(cands)}"})
    return rows, check


def main():
    rows, check = build()
    (HERE / "cases-dw04-b.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    print(json.dumps({k: v for k, v in check.items() if k != "requests"} | {"http_requests": len(check["requests"])}, indent=1))


if __name__ == "__main__":
    main()
