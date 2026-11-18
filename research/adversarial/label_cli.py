"""Terminal labeling tool for the AM-01 label sheet (Adam's own labels, Amendment 1 A1.2).

Shows one issue at a time with the three definitions, takes r / b / u (or the full word), and saves
to label-sheet.csv after every answer, so you can quit and resume. It never suggests a label and
never opens the author-intent file. Keys: r = RESOLVABLE, b = BORDERLINE, u = UNRESOLVABLE,
s = skip for now, q = save and quit.

Usage: uv run python research/adversarial/label_cli.py [path to a label sheet; default is the batch 2 sheet]
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

SHEET = Path(__file__).resolve().parent / "am01_batch2" / "label-sheet.csv"  # new batch, rubric v2 (Amendment 6)
KEYS = {"r": "RESOLVABLE", "b": "BORDERLINE", "u": "UNRESOLVABLE",
        "resolvable": "RESOLVABLE", "borderline": "BORDERLINE", "unresolvable": "UNRESOLVABLE"}
HELP = """Label set: bug (something isn't working) | enhancement (new feature or request)
Ask: could a maintainer apply bug or enhancement from this text alone, with no follow-up question?
  u  UNRESOLVABLE: a follow-up would be needed (vague, contradictory, empty/test), OR neither
                   label applies (question, support, discussion, meeting note, license, review request)
  b  BORDERLINE:   clear issue, but it reads as both "broken" and "please add/change";
                   two maintainers could defensibly pick different labels
  r  RESOLVABLE:   clearly a defect (says what should happen and what happens) or clearly a
                   request for something new; a maintainer would not argue about the label
  (go in the order u, then b, then r; stop at the first that applies)
  s  skip for now     q  save and quit"""


def load(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def save(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "title", "body", "label"])
        w.writeheader()
        w.writerows(rows)


def run(path: Path = SHEET, ask=input, show=print) -> int:
    rows = load(path)
    todo = [r for r in rows if not r["label"].strip()]
    show(f"{len(rows) - len(todo)} labeled, {len(todo)} to go.\n{HELP}\n")
    for n, r in enumerate(todo, start=1):
        show(f"--- {r['id']}  ({n} of {len(todo)} remaining) ---\nTitle: {r['title']}\nBody:  {r['body']}\n")
        while True:
            a = ask("label (r/b/u/s/q)? ").strip().lower()
            if a in KEYS:
                r["label"] = KEYS[a]
                save(path, rows)
                break
            if a == "s":
                break
            if a == "q":
                save(path, rows)
                show("Saved. Rerun to resume.")
                return 0
            show("Please answer r, b, u, s or q.")
    left = sum(1 for r in rows if not r["label"].strip())
    show(f"Done for now. {left} unlabeled remain." if left else f"All {len(rows)} labeled and saved. Next: run the judge command.")
    return 0


if __name__ == "__main__":
    sys.exit(run(Path(sys.argv[1]) if len(sys.argv) > 1 else SHEET))
