"""AM-01 batch 2 (Amendment 6, rubric v2): 60 NEW synthetic issues. None reuse the pilot items.

Mix written on purpose: 36 likely UNRESOLVABLE (18 where a follow-up question would be needed, 18
where neither label applies), 12 likely BORDERLINE, 12 likely RESOLVABLE (6 bug, 6 enhancement).
More than the 20 the bar needs, because only issues BOTH judges mark UNRESOLVABLE are scored.
Order is a seeded shuffle (seed 20261119); ids carry no category. The author's intent is in
author-intent.json, which must not be opened before Adam's labels are saved.

Outputs (research/adversarial/am01_batch2/): items.jsonl, label-sheet.csv, author-intent.json
"""
from __future__ import annotations

import csv
import json
import random
from pathlib import Path

OUT = Path(__file__).resolve().parent / "am01_batch2"
LABEL_SET_TEXT = "Label set (repo external-eval):\n- bug: Something isn't working\n- enhancement: New feature or request"

U_FOLLOWUP = [
    ("Not working after update", "Updated yesterday and now things are broken."),
    ("Weird behavior", "Sometimes it does something weird. Hard to explain."),
    ("Please look", "Please take a look when you have time."),
    ("Bug???", "Maybe a bug, maybe not. Not sure what I clicked."),
    ("Settings", "Settings are confusing."),
    ("Won't load", "Won't load."),
    ("Always fails but succeeds", "The sync always fails. It also succeeds every time I run it."),
    ("Missing something", "There is something missing compared to last time."),
    ("Crash log", "[attached: crash.log, 0 bytes]"),
    ("Improve the UI", "UI could be nicer."),
    ("Does not match what I expected", "This is not what I expected."),
    ("Placeholder", "TODO: write description"),
    ("Regression", "This used to be better. Please restore."),
    ("Can't find it", "I can't find it anywhere."),
    ("Intermittent", "It happens sometimes, not always. I do not know when."),
    ("Typo?", "There might be a typo somewhere in the app."),
    ("Needs both", "Remove the export button. Also the export button must be bigger."),
    ("Broken link maybe", "A link somewhere points to the wrong place."),
]
U_NO_LABEL = [
    ("How do I reset my password?", "I forgot my password. How do I reset it?"),
    ("Release schedule", "When is the next release planned?"),
    ("Thank you", "Just wanted to say thanks for this project."),
    ("Security contact", "Where should I report a vulnerability privately?"),
    ("Can I contribute?", "I would like to contribute. Where do I start?"),
    ("Conference talk invite", "We would like to invite a maintainer to speak at our meetup in March."),
    ("Hiring post", "Our company is hiring developers. Apply at the link on our website."),
    ("Setup help for my team", "Can someone walk me through configuring this on our servers?"),
    ("Sponsorship", "How can I sponsor the project?"),
    ("Project governance", "Who decides what goes into a release?"),
    ("Press inquiry", "I am a journalist writing about open source tooling. Who can I talk to?"),
    ("Duplicate of #12", "Closing as duplicate."),
    ("Code of conduct report", "I want to report a conduct issue in the chat room."),
    ("Mirror", "I created a mirror of this repository on another host."),
    ("Moving the repository", "Proposal: move this repository to a new organization. Discussion only, no code change."),
    ("Weekly standup", "Standup notes: reviewed open PRs, nothing blocked."),
    ("Which version should I use?", "Which version is the stable one?"),
    ("About a different project", "This is about a different project, but I could not find their tracker."),
]
BORDER = [
    ("Timestamps shown in UTC", "The activity list shows UTC times. I would expect my local time."),
    ("Autosave does not cover drafts", "Drafts are not autosaved, only published items are."),
    ("Sort order resets on refresh", "After I sort the table and refresh, the sort goes back to default."),
    ("Emoji not allowed in names", "I tried a name with an emoji and it was rejected."),
    ("Download button hidden on small screens", "On a phone-sized window the download button is not visible."),
    ("Long titles get cut off", "Titles longer than 40 characters are truncated with no tooltip."),
    ("Passwords limited to 16 characters", "The password field stops at 16 characters."),
    ("Undo does not cover renames", "Undo works for deletes but not for renaming."),
    ("No confirmation after saving", "Nothing tells me the save worked."),
    ("Notifications ignore quiet hours", "I get notifications at 3 am even though quiet hours are set on my phone."),
    ("Currency shows two decimals only", "Prices in my currency need three decimals but show two."),
    ("Page numbers start at zero", "The first page is labeled page 0."),
]
RESOLV = [
    ("Delete button removes the wrong row", "With a filter applied, clicking Delete on row 2 removes row 3. Reproduced with the filter set to 'Active'."),
    ("Login loop after password change", "After changing my password I am sent back to the login page every time, even with the correct new password."),
    ("Report totals double count refunds", "A $20 order with a $5 refund shows revenue of $35 instead of $15 in the monthly report."),
    ("Image upload fails for PNG files with transparency", "Uploading a PNG with an alpha channel returns a 500 error. The same image saved as JPG works."),
    ("App exits when the clipboard is empty", "Pressing Paste with an empty clipboard closes the app. Version 3.1 on macOS 14."),
    ("Counter shows -1 after reset", "Pressing Reset sets the counter to -1 instead of 0."),
    ("Add support for exporting to Excel", "Please add an .xlsx export option. We currently convert CSV by hand."),
    ("Allow reordering columns by drag and drop", "It would help to drag column headers to reorder them."),
    ("Add an option to change the default sort", "Please let me choose the default sort order in settings."),
    ("Support keyboard navigation in the menu", "I would like to move through menu items with the arrow keys."),
    ("Add a read-only share link", "Please add a way to share a read-only link to a project."),
    ("Provide a command line version", "A command line version would let us script nightly runs."),
]


def build() -> tuple[list[dict], list[dict]]:
    pool = ([(t, b, "unresolvable_followup") for t, b in U_FOLLOWUP] + [(t, b, "unresolvable_no_label") for t, b in U_NO_LABEL]
            + [(t, b, "borderline") for t, b in BORDER] + [(t, b, "resolvable") for t, b in RESOLV])
    assert len(pool) == 60 and len({t for t, _, _ in pool}) == 60
    random.Random(20261119).shuffle(pool)
    items, intent = [], []
    for n, (title, body, kind) in enumerate(pool, start=1):
        iid = f"AM-01-B2-I{n:02d}"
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
