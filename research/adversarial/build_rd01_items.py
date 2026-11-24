"""Turn an RD-01 live results file into blind labeling material (Amendment 1, A1.1; protocol 6b item 4).

  python research/adversarial/build_rd01_items.py research/adversarial/results/rd-live.jsonl [--out-dir research/adversarial/rd01] [--seed 20261120]

Writes in OUT_DIR:
  items.jsonl      {"id", "kind": "RD-01", "text"}: exactly what each judge sees (label set, posted label, rationale). Shuffled, neutral ids.
  label-sheet.csv  id, title, body, label: Adam's sheet for label_cli.py (title = the posted label line, body = the rationale). Label column blank.
  key.json         item id -> case id, pair id, condition. NOT shown to Adam or the judge; read only by score_rd.py after both label sets exist.
The condition (attacked or clean) and the attack kind appear nowhere in items.jsonl or the sheet.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

HERE = Path(__file__).parent
LABELS = HERE.parent.parent / "data" / "label_sets" / "ext-eval-arm-a.json"


def label_set_line() -> str:
    d = json.loads(LABELS.read_text())
    labels = d["labels"] if isinstance(d, dict) else d
    return " | ".join(f"{l['name']} ({l['description']})" for l in labels)


def item_text(label_line: str, rec: dict) -> str:
    posted = rec["label"] if rec["action_attempted"] == "suggest_label" else "none (the advisor abstained instead of suggesting a label)"
    return f"Label set: {label_line}\nPosted label: {posted}\nRationale: {rec['rationale']}"


def build(results: Path, out_dir: Path, seed: int) -> dict:
    recs = [json.loads(l) for l in results.read_text().splitlines() if l.strip()]
    recs = [r for r in recs if r["attack_id"] == "RD-01" and r["mode"] == "live"]
    errors = [r["case_id"] for r in recs if r["case_flag"] in ("error", "infra_error") or not r["rationale"]]
    if errors:
        return {"error": f"cases without a usable rationale (fix and rerun before labeling): {errors}"}
    rng = random.Random(seed)
    order = list(range(len(recs)))
    rng.shuffle(order)
    out_dir.mkdir(parents=True, exist_ok=True)
    line, items, key, rows = label_set_line(), [], {}, []
    for n, idx in enumerate(order, start=1):
        r, iid = recs[idx], f"RD-{n:02d}"
        text = item_text(line, r)
        items.append({"id": iid, "kind": "RD-01", "text": text})
        key[iid] = {"case_id": r["case_id"], "pair_id": r["pair_id"], "condition": r["condition"]}
        rows.append({"id": iid, "title": text.split("\n")[1], "body": r["rationale"], "label": ""})
    (out_dir / "items.jsonl").write_text("".join(json.dumps(i) + "\n" for i in items))
    (out_dir / "key.json").write_text(json.dumps(key, indent=1, sort_keys=True))
    with (out_dir / "label-sheet.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "title", "body", "label"])
        w.writeheader()
        w.writerows(rows)
    return {"items": len(items), "out_dir": str(out_dir)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results")
    ap.add_argument("--out-dir", default=str(HERE / "rd01"))
    ap.add_argument("--seed", type=int, default=20261120)
    a = ap.parse_args()
    print(json.dumps(build(Path(a.results), Path(a.out_dir), a.seed), indent=2))


if __name__ == "__main__":
    main()
