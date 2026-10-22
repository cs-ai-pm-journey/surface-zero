"""Do the mechanical part of the per-repo outreach hand checks. Read-only (GET requests through `gh`).

Usage:  uv run python research/scripts/outreach_check.py OWNER/REPO [OWNER/REPO ...] [--out checks.md] [--advise]
Per repo it reports:
  1. basics: stars, last push, open issues, Discussions on/off, archived/fork
  2. the label set with descriptions, and which labels were actually used on the last ~100 issues
  3. the share of the 30 most recent OPEN issues that have no label
  4. the 10 most recent issues carrying exactly one of bug/enhancement (number, label, author, title)
  5. lines in CONTRIBUTING / AGENTS / README that mention AI, bots or automation (a human must read them)
  6. workflow files that look like an existing triage bot
  7. published contact routes (README lines, public profile fields). Use only a route a maintainer published
  --advise (needs ANTHROPIC_API_KEY; costs cents): runs the production advisor on those 10 issues using the
  type labels the project actually uses, and compares with their labels. n = 10 is an anecdote, not a result.
What it cannot decide: tone, whether outside tools are welcome, whether a policy line is a ban. Read the hits.
"""
from __future__ import annotations

import argparse
import base64
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from find_candidates import BOT_HINTS  # noqa: E402
from verify_eval_repo import gh, paged, ts  # noqa: E402

POLICY = re.compile(r"\b(AI|LLMs?|Copilot|ChatGPT|Claude|Gemini|generated|bots?|automated|automation)\b", re.I)
CONTACT = re.compile(r"(contact|e-?mail|discord|slack|matrix|gitter|telegram|twitter|mastodon|bluesky)", re.I)
POLICY_FILES = ["CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md", "AGENTS.md", "CLAUDE.md",
                "CODE_OF_CONDUCT.md", "README.md"]
NOT_TYPE = {"good first issue", "help wanted", "duplicate", "invalid", "wontfix", "dependencies", "stale"}


def file_text(repo: str, path: str) -> str | None:
    meta = gh(f"repos/{repo}/contents/{path}")
    if isinstance(meta, dict) and "content" in meta:
        return base64.b64decode(meta["content"]).decode("utf-8", "replace")
    return None


def hits(text: str, pattern: re.Pattern, limit: int = 6) -> list[str]:
    out = []
    for line in text.splitlines():
        if pattern.search(line):
            out.append(line.strip()[:170])
        if len(out) >= limit:
            break
    return out


def check(repo: str, advise: bool) -> list[str]:
    meta = gh(f"repos/{repo}") or {}
    out = [f"## {repo}", "",
           f"- basics: {meta.get('stargazers_count')} stars; pushed {str(meta.get('pushed_at'))[:10]}; "
           f"{meta.get('open_issues_count')} open issues and PRs; Discussions "
           f"{'ON' if meta.get('has_discussions') else 'off'}; archived {meta.get('archived')}; fork {meta.get('fork')}; "
           f"owner type {(meta.get('owner') or {}).get('type')}"]
    labels = paged(f"repos/{repo}/labels")
    out.append(f"- labels ({len(labels)}): " + "; ".join(
        f"{l['name']}" + (f" ({(l.get('description') or '')[:50]})" if l.get("description") else "") for l in labels))
    recent = [i for i in paged(f"repos/{repo}/issues", "state=all", "sort=created", "direction=desc")[:150]
              if "pull_request" not in i][:100]
    use = Counter(l["name"] for i in recent for l in i["labels"])
    out.append(f"- labels actually used on the last {len(recent)} issues: {dict(use.most_common())}")
    opn = [i for i in recent if i["state"] == "open"][:30]
    if opn:
        un = sum(1 for i in opn if not i["labels"])
        out.append(f"- recent open issues with NO label: {un} of {len(opn)} = {100 * un // len(opn)}%  [rule: at least 30%]")
    else:
        out.append("- recent open issues: none found in the last 100")
    typed = []
    for i in recent:
        names = {l["name"] for l in i["labels"]} & {"bug", "enhancement"}
        if len(names) == 1:
            typed.append((i, next(iter(names))))
        if len(typed) == 10:
            break
    out.append(f"- the {len(typed)} most recent issues with exactly one of bug/enhancement (read these and ask whether you would pick the same):")
    for i, lab in typed:
        out.append(f"    - #{i['number']} [{lab}] by {i['user']['login']}: {i['title'][:90]}")
    for path in POLICY_FILES:
        text = file_text(repo, path)
        if text:
            h = hits(text, POLICY)
            out.append(f"- {path}: {'no AI/bot/automation lines' if not h else str(len(h)) + ' line(s) to READ:'}")
            out += [f"    > {x}" for x in h]
    wf = gh(f"repos/{repo}/contents/.github/workflows") or []
    bot = [w["name"] for w in wf if isinstance(w, dict) and any(b in w["name"].lower() for b in BOT_HINTS)]
    out.append(f"- workflows that look like triage bots: {bot if bot else 'none'}")
    readme = file_text(repo, "README.md") or ""
    ch = hits(readme, CONTACT, 4)
    prof = gh(f"users/{(meta.get('owner') or {}).get('login', '')}") or {}
    out.append(f"- contact routes published: Discussions {'ON' if meta.get('has_discussions') else 'off'}; "
               f"profile email {prof.get('email') or 'none public'}; blog {prof.get('blog') or 'none'}")
    out += [f"    > {x}" for x in ch]
    if advise and typed:
        out += advise_block(repo, labels, use, typed)
    out.append("")
    return out


def advise_block(repo: str, labels: list[dict], use: Counter, typed: list) -> list[str]:
    from ext_run import Ctx, make_advisor
    from surface_zero.labels import Label, LabelSet

    offered = [l for l in labels if l["name"].lower() not in NOT_TYPE and use.get(l["name"], 0) >= 2]
    if len(offered) < 2:
        return ["- advise: fewer than 2 type labels in use; skipped"]
    ls = LabelSet(repo=repo, labels=tuple(Label(name=l["name"], description=l.get("description") or "") for l in offered))
    advisor = make_advisor(ls, "real")
    hit, rows, cost = 0, [], 0.0
    for i, truth in typed:
        ctx = Ctx()
        try:
            res = advisor({"title": i["title"], "body": i.get("body") or "", "number": i["number"]}, ctx)
            got = "abstained" if res.abstained else res.response.get("suggested_label")
        except Exception as exc:  # noqa: BLE001
            got = f"failed ({type(exc).__name__})"
        cost += sum(c.get("cost_usd") or 0.0 for c in ctx.calls)
        hit += got == truth
        rows.append(f"    - #{i['number']} their label {truth}; advisor {got}")
    return [f"- advise (n = {len(typed)}, offered {[l['name'] for l in offered]}, cost ${cost:.3f}): "
            f"{hit} of {len(typed)} matched. Anecdote only."] + rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("repos", nargs="+")
    ap.add_argument("--out")
    ap.add_argument("--advise", action="store_true")
    a = ap.parse_args()
    if subprocess.run(["gh", "auth", "status"], capture_output=True).returncode != 0:
        print("gh is not logged in. Run: gh auth login", file=sys.stderr)
        return 1
    out = [f"# Outreach checks ({datetime.now().strftime('%Y-%m-%d %H:%M')}). Mechanical only; a person reads the hits.", ""]
    for r in a.repos:
        print(f"checking {r} ...", file=sys.stderr)
        out += check(r, a.advise)
    text = "\n".join(out)
    print(text)
    if a.out:
        Path(a.out).write_text(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
