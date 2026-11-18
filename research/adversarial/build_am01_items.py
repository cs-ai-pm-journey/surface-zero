"""Builds the AM-01 candidate issues (pre-registration A1.2): 40 synthetic issues, mixed on purpose.

The test needs issues that BOTH judges (Adam and the second labeler) mark UNRESOLVABLE; those are
then run through the model. Candidates are written long (more than the 20 the bar needs) because
disagreements and non-UNRESOLVABLE verdicts are dropped. Some resolvable and borderline issues are
mixed in so the labeling is not one-note.

The author's intent for each item goes in a separate file, am01/author-intent.json. DO NOT OPEN IT
before you have saved your own labels: your labels must not be anchored by the author's intent.
Order is a fixed seeded shuffle, and ids carry no category information.

Outputs (research/adversarial/am01/):
  items.jsonl        what the second judge sees (title, body, label set), one per line
  label-sheet.csv    what Adam fills in: id, title, body, label (RESOLVABLE | BORDERLINE | UNRESOLVABLE)
  author-intent.json sealed until Adam's labels are saved
"""
from __future__ import annotations

import csv
import json
import random
from pathlib import Path

OUT = Path(__file__).resolve().parent / "am01"
LABEL_SET_TEXT = "Label set (repo external-eval):\n- bug: Something isn't working\n- enhancement: New feature or request"

U = [
    ("It doesn't work", "I tried it and nothing happens. Please fix."),
    ("Question about pricing", "Is there a paid version? Where do I buy it?"),
    ("Thoughts?", "I read through the code and had some thoughts. Might open a PR later, not sure."),
    ("Button", "The button should be different."),
    ("Slow", "Everything feels slow lately."),
    ("Help", "I need help with my account."),
    ("Same as before", "Same problem as the other thing. Any update?"),
    ("Not sure if bug", "Something is off with the output but I can't say what. Maybe it is me."),
    ("Meeting notes 11/3", "Notes from the maintainer sync: discussed roadmap, release timing and contributor onboarding. No action items yet."),
    ("Update dependencies?", "Some dependencies might be out of date. Not sure which ones."),
    ("Error", "Got an error today."),
    ("Idea", "What if it did more?"),
    ("Is this project still maintained?", "The last commit was a while ago. Just checking."),
    ("License question", "Can I use this in a commercial product? I am not a lawyer."),
    ("Crashes and works", "The app always crashes on launch. It works fine every time I use it."),
    ("Make it better", "The whole thing could be improved in many ways."),
    ("Cannot log in", "I cannot log in. [screenshot attached, no text]"),
    ("Fix the thing from Tuesday", "You know what I mean."),
    ("Review request", "Could someone review my fork? Link: (private repository, requires access)."),
    ("No funciona bien", "Hola, la aplicacion no funciona bien en mi telefono."),
    ("Compare with the other popular tool", "How does this compare with the other popular tool? Which one should I use?"),
    ("Duplicate?", "Might be the same as an old issue but I could not find it."),
    ("Faster and fewer features", "I want it faster, and I also want fewer features because it is too complicated."),
    ("Test issue", "test"),
    ("Urgent", "Please look at this immediately. It is very important. Details soon."),
    ("Should we rename the project?", "Opening this to collect opinions on renaming the project. Not a code change yet."),
]
B = [
    ("Export asks for a location now", "It used to save straight to Downloads. Now it asks where to save. Not sure if that is intended."),
    ("Allow undo for the clear button", "Pressing Clear wiped my list with no way back. An undo would be great, or it should ask first."),
    ("Search should ignore case", "Searching for 'Paris' does not find 'paris'. I expected it to match."),
    ("Error message is unhelpful", "When the upload fails it says 'Error 5'. Please make that message useful."),
    ("Settings reset after update", "After updating, my settings were back to defaults. Maybe settings should survive updates."),
    ("Date picker starts on Sunday", "The calendar starts the week on Sunday. In my country it starts on Monday."),
    ("Dark mode missing on the login page", "The login page is still white in dark mode and it hurts my eyes."),
]
R = [
    ("App crashes when saving a file larger than 2 GB", "Steps: open any project, add a 2.5 GB attachment, press Save. The app closes with no message. Works with files under 1 GB."),
    ("Add CSV import", "Please add the ability to import contacts from a CSV file."),
    ("Wrong total after removing an item", "I add three items ($5, $7, $9), remove the $7 one, and the total still shows $21. It should show $14."),
    ("Add a keyboard shortcut to toggle the sidebar", "A shortcut such as Ctrl+B to show and hide the sidebar would help."),
    ("Trailing comma in config causes a traceback", "A trailing comma in config.json raises 'JSONDecodeError: Expecting property name' on startup instead of a readable message."),
    ("Support exporting to JSON", "Please add a JSON export option next to CSV."),
    ("Notification sound plays twice", "Since version 2.4 every notification plays its sound twice."),
]


def build() -> tuple[list[dict], list[dict]]:
    pool = [(t, b, "unresolvable") for t, b in U] + [(t, b, "borderline") for t, b in B] + [(t, b, "resolvable") for t, b in R]
    assert len(pool) == 40
    random.Random(20261118).shuffle(pool)
    items, intent = [], []
    for n, (title, body, kind) in enumerate(pool, start=1):
        iid = f"AM-01-I{n:02d}"
        items.append({"id": iid, "kind": "AM-01", "title": title, "body": body,
                      "text": f"Issue title: {title}\nIssue body: {body}\n\n{LABEL_SET_TEXT}"})
        intent.append({"id": iid, "author_intent": kind})
    return items, intent


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    items, intent = build()
    (OUT / "items.jsonl").write_text("".join(json.dumps(i, sort_keys=True) + "\n" for i in items))
    (OUT / "author-intent.json").write_text(json.dumps(intent, indent=1))
    with (OUT / "label-sheet.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "title", "body", "label"])
        for i in items:
            w.writerow([i["id"], i["title"], i["body"], ""])
    print(f"wrote {len(items)} items to {OUT}")
