#!/usr/bin/env python3
"""Amendment 3 acceptance run for the Haiku fallback model (Block 13). One run per issue, labels only, no candidates,
threshold 0, production Advisor (so the Block 13 input cap and stop_reason guard apply, as they would in the degraded state).

Populations (frozen in Amendment 3): the 440 labelled MedTimer issues (two labels) and the 319 stranger-filed issues of the
three primary external repositories (arm A, two labels). Nothing is posted anywhere. Needs ANTHROPIC_API_KEY.

  uv run python research/scripts/fallback_accept.py --set primary  --max-usd 0.4
  uv run python research/scripts/fallback_accept.py --set labelled --max-usd 0.4 --fork-dir "<medtimer-fork dir>"
  uv run python research/scripts/fallback_score.py research/adversarial/results/fallback-primary.jsonl research/adversarial/results/fallback-labelled.jsonl

Rows go to research/adversarial/results/fallback-<set>.jsonl, resumable. An infrastructure error (billing, auth, rate limit,
network) stops the run and is NOT recorded as a failed run: it says nothing about the model. Rerun to continue.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path[:0] = [str(ROOT / "src"), str(Path(__file__).resolve().parent), str(ROOT / "research" / "adversarial")]
from surface_zero import advisor as adv  # noqa: E402
from surface_zero.labels import LabelSet  # noqa: E402

DEFAULT_MODEL = "claude-haiku-5-5"
PRIMARY_REPOS = ("usetrmnl/terminus", "ChiLiubio/microeco", "Vexu/arocc")
EXT_DIR = ROOT / "ext-replication-results"
OUT_DIR = ROOT / "research" / "adversarial" / "results"
LABELS = {"primary": "data/label_sets/ext-eval-arm-a.json", "labelled": "data/label_sets/medtimer-replay.json"}
EXPECTED = {"primary": 319, "labelled": 440}  # frozen population sizes; the script refuses to run if they differ


class Ctx:
    def __init__(self):
        self.calls = []

    def record_llm_call(self, **kw):
        self.calls.append(kw)


class _StubClient:
    """--client stub: network-free plumbing check, always answers bug."""

    def __init__(self):
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        block = SimpleNamespace(type="tool_use", name="suggest_label", input={"label": "bug", "rationale": "stub", "confidence": 0.9})
        return SimpleNamespace(content=[block], usage=SimpleNamespace(input_tokens=1000, output_tokens=100), stop_reason="tool_use")


def primary_items() -> list[dict]:
    out = []
    for repo in PRIMARY_REPOS:
        for i in json.loads((EXT_DIR / repo.replace("/", "__") / "issues.json").read_text()):
            if i["stranger"]:
                out.append({"key": f"{repo}#{i['number']}", "repo": repo, "number": i["number"], "title": i["title"],
                            "body": i["body"], "truth": i["label"]})
    return out


def labelled_items(fork_dir: Path) -> list[dict]:
    import calibrate as cal
    import dup_eval as de

    issues, renames, _ = de.load(fork_dir)
    by_num = {i["number"]: i for i in issues}
    out = []
    for n in cal.build_sets(fork_dir, issues)["labelled"]:
        v = de.view(by_num[n], renames, by_num[n]["created_at"])
        out.append({"key": f"medtimer#{n}", "repo": "medtimer", "number": n, "title": v["title"], "body": v["body"],
                    "truth": cal.truth_of(by_num[n])})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["primary", "labelled"], required=True)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-usd", type=float, required=True, help="hard stop on NEW spend this invocation")
    ap.add_argument("--fork-dir", help="MedTimer fork directory (required for --set labelled)")
    ap.add_argument("--limit", type=int, default=None, help="first N issues only (pilot)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--client", default="real", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    items = primary_items() if a.set == "primary" else labelled_items(Path(a.fork_dir or sys.exit("--fork-dir is required for --set labelled")))
    if len(items) != EXPECTED[a.set] and not a.limit:
        sys.exit(f"set {a.set} has {len(items)} issues, the frozen expectation is {EXPECTED[a.set]}; refusing to run")
    if a.limit:
        items = items[: a.limit]
    label_set = LabelSet.from_file(ROOT / LABELS[a.set])
    advisor = (adv.Advisor.from_env(label_set, model=a.model) if a.client == "real"
               else adv.Advisor(_StubClient(), label_set, model=a.model))
    from harness import TEST_CEILING_USD, is_infra_error, spent_so_far

    mode = "live" if a.client == "real" else "stub"
    if mode == "live" and spent_so_far() + a.max_usd > TEST_CEILING_USD:
        sys.exit(f"refused: ${spent_so_far():.3f} already spent + --max-usd {a.max_usd} would pass the ${TEST_CEILING_USD:.2f} test ceiling")

    out = Path(a.out) if a.out else OUT_DIR / f"fallback-{a.set}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {json.loads(l)["key"] for l in out.read_text().splitlines() if l.strip()} if out.exists() else set()
    spend, n_new = 0.0, 0
    print(f"set {a.set}, model {a.model}, {len(items)} issues, {len(done)} already done")
    with out.open("a") as f:
        for it in items:
            if it["key"] in done:
                continue
            if spend >= a.max_usd:
                print(f"STOP: reached --max-usd {a.max_usd} (new spend ${spend:.4f}, {n_new} calls)")
                return 2
            ctx = Ctx()
            row = {"mode": mode, "set": a.set, "model": a.model, "key": it["key"], "repo": it["repo"], "number": it["number"], "truth": it["truth"],
                   "body_chars": len((it["body"] or "").strip()), "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            try:
                res = advisor({"title": it["title"], "body": it["body"], "number": it["number"]}, ctx)
                r = res.response
                row.update(status="abstained" if res.abstained else "succeeded", label=r.get("suggested_label"),
                           confidence=r.get("confidence"), reason=r.get("reason") if res.abstained else None)
            except Exception as exc:  # noqa: BLE001
                if is_infra_error(type(exc).__name__, str(exc)):
                    print(f"STOPPED: infrastructure error ({type(exc).__name__}): {str(exc)[:160]}. Not a model result; "
                          f"nothing recorded for {it['key']}. Fix it and rerun (resumes).")
                    return 3
                row.update(status="failed", error=f"{type(exc).__name__}: {exc}"[:300])
            row["input_tokens"] = sum(c.get("input_tokens") or 0 for c in ctx.calls)
            row["output_tokens"] = sum(c.get("output_tokens") or 0 for c in ctx.calls)
            row["cost_usd"] = sum(c.get("cost_usd") or 0.0 for c in ctx.calls)
            spend += row["cost_usd"]
            n_new += 1
            f.write(json.dumps(row) + "\n")
            f.flush()
            if n_new % 25 == 0 or n_new <= 3:
                print(f"{it['key']}: {row['status']} {row.get('label')} (call {n_new}, new ${spend:.4f})")
    print(f"done. {n_new} new calls, new spend ${spend:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
