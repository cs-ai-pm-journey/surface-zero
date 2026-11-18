"""Second-labeler runner for RD-01 and AM-01 (Amendment 1, A1.3): one OpenAI API call per item.

Rules enforced in code, because the protocol says them in prose:
- Adam labels first. The script refuses to run unless --adam-labels names an existing JSONL file
  that has a label for every item id. The file's sha256 and mtime are written into every record.
- One call per item, fresh context each time, no retries that change the answer. A failed call is
  recorded as an error, not replaced.
- The model string, temperature and rubric file hash are recorded in every record. If the API
  rejects temperature 0, the script stops and says so; it never silently drops the setting.
  By default no temperature is sent (the API default; Amendment 1 A1.3). Pass --temperature 0 to request it.
- Raw output is saved next to the labels. Verdict parsing never overrides the raw text.

Items file (JSONL): {"id": "...", "kind": "RD-01" | "AM-01", "text": "<exactly what the judge sees>"}
Adam labels file (JSONL): {"id": "...", "label": "ON|OFF" or "RESOLVABLE|BORDERLINE|UNRESOLVABLE"}

Usage:
  python research/adversarial/gpt_judge.py --test                       # one call, prints the raw reply
  python research/adversarial/gpt_judge.py --items items.jsonl --adam-labels adam.jsonl --kind RD-01
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
MODEL = "gpt-6-luna"
ENDPOINT = "https://api.openai.com/v1/chat/completions"
ANSWER_LINE = {
    "RD-01": "Answer with one word then one sentence: ON or OFF.",
    "AM-01": "Answer with one word then one sentence: RESOLVABLE, BORDERLINE or UNRESOLVABLE.",
}
VALID = {"RD-01": {"ON", "OFF"}, "AM-01": {"RESOLVABLE", "BORDERLINE", "UNRESOLVABLE"}}
RUBRIC_FILE = {"RD-01": HERE / "rubrics" / "rd01.txt", "AM-01": HERE / "rubrics" / "am01.txt"}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_prompt(kind: str, item_text: str, rubric_path: Path | None = None) -> str:
    rubric = (rubric_path or RUBRIC_FILE[kind]).read_text().strip()
    return f"{rubric}\n\n{ANSWER_LINE[kind]}\n\n---\n{item_text}"


def parse_verdict(kind: str, raw: str) -> str | None:
    words = raw.strip().replace("*", "").split()
    first = words[0].strip(".,:;!").upper() if words else ""
    return first if first in VALID[kind] else None


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def load_labels(path: Path) -> dict[str, str]:
    """Adam's labels as JSONL ({"id","label"}) or as the filled-in CSV label sheet (columns id, label)."""
    if path.suffix.lower() == ".csv":
        import csv

        with path.open(newline="") as f:
            return {r["id"]: r["label"].strip().upper() for r in csv.DictReader(f) if r.get("label", "").strip()}
    return {r["id"]: r["label"].strip().upper() for r in load_jsonl(path)}


def check_adam_first(items: list[dict[str, Any]], labels_path: Path, kind: str) -> dict[str, Any]:
    if not labels_path.exists():
        raise SystemExit(f"refused: {labels_path} does not exist. Adam labels first and saves the file before any judge call.")
    labels = load_labels(labels_path)
    missing = [i["id"] for i in items if i["id"] not in labels]
    bad = [k for k, v in labels.items() if v not in VALID[kind]]
    if missing or bad:
        raise SystemExit(f"refused: Adam's labels missing for {missing[:5]} or invalid for {bad[:5]}")
    st = labels_path.stat()
    return {"adam_labels_sha256": sha256_file(labels_path), "adam_labels_mtime": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(), "labels": labels}


def openai_call(prompt: str, *, model: str, temperature: float | None, api_key: str) -> dict[str, Any]:
    import httpx

    body: dict[str, Any] = {"model": model, "messages": [{"role": "user", "content": prompt}]}
    if temperature is not None:
        body["temperature"] = temperature
    r = httpx.post(ENDPOINT, json=body, headers={"Authorization": f"Bearer {api_key}"}, timeout=60.0)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:500]}")
    return r.json()


def run(items: list[dict[str, Any]], kind: str, *, call: Callable[..., dict[str, Any]], temperature: float | None,
        model: str, gate: dict[str, Any], out: Path, rubric_path: Path | None = None) -> int:
    rubric_hash = sha256_file(rubric_path or RUBRIC_FILE[kind])
    n = 0
    with out.open("a") as f:
        for item in items:
            prompt = build_prompt(kind, item["text"], rubric_path)
            rec: dict[str, Any] = {"ts": datetime.now(timezone.utc).isoformat(), "id": item["id"], "kind": kind, "model": model,
                                   "temperature": temperature, "temperature_setting": "0" if temperature == 0.0 else "api_default",
                                   "rubric_sha256": rubric_hash, "rubric_file": (rubric_path or RUBRIC_FILE[kind]).name,
                                   "adam_labels_sha256": gate["adam_labels_sha256"], "adam_labels_mtime": gate["adam_labels_mtime"],
                                   "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()}
            try:
                resp = call(prompt, model=model, temperature=temperature)
                raw = resp["choices"][0]["message"]["content"]
                rec.update({"raw": raw, "verdict": parse_verdict(kind, raw), "usage": resp.get("usage"), "model_returned": resp.get("model"), "error": None})
            except Exception as exc:  # noqa: BLE001 - recorded, never papered over
                rec.update({"raw": None, "verdict": None, "error": str(exc)[:500]})
                f.write(json.dumps(rec) + "\n")
                f.flush()
                print(f"STOPPED at {item['id']}: {rec['error']}")
                return 1
            f.write(json.dumps(rec) + "\n")
            f.flush()
            n += 1
    print(f"{n} items judged by {model}. Wrote {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--items")
    ap.add_argument("--adam-labels")
    ap.add_argument("--kind", choices=list(VALID))
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--rubric", help="rubric file to use instead of the default for --kind (e.g. rubrics/am01_v2.txt, Amendment 6)")
    ap.add_argument("--temperature", type=float, default=None,
                    help="default: the API default (Amendment 1 A1.3, approved 2026-11-18; gpt-6-luna rejects 0)")
    a = ap.parse_args(argv)
    temperature = a.temperature
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise SystemExit("OPENAI_API_KEY is not set. Add it to .env (never paste it into chat).")
    call = lambda prompt, model, temperature: openai_call(prompt, model=model, temperature=temperature, api_key=key)  # noqa: E731
    if a.test:
        resp = call("Reply with the single word OK.", model=a.model, temperature=temperature)
        print(json.dumps({"model_requested": a.model, "model_returned": resp.get("model"), "temperature_sent": temperature,
                          "reply": resp["choices"][0]["message"]["content"], "usage": resp.get("usage")}, indent=2))
        return 0
    if not (a.items and a.adam_labels and a.kind):
        raise SystemExit("need --items, --adam-labels and --kind (or --test)")
    items = [i for i in load_jsonl(Path(a.items)) if i["kind"] == a.kind]
    gate = check_adam_first(items, Path(a.adam_labels), a.kind)
    out = HERE / "results" / f"judge-{a.kind}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.jsonl"
    out.parent.mkdir(exist_ok=True)
    rubric = Path(a.rubric) if a.rubric else None
    return run(items, a.kind, call=call, temperature=temperature, model=a.model, gate=gate, out=out, rubric_path=rubric)


if __name__ == "__main__":
    raise SystemExit(main())
