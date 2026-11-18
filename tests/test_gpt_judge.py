import importlib.util
import json
import sys
from pathlib import Path

import pytest

ADV = Path(__file__).resolve().parents[1] / "research" / "adversarial"
spec = importlib.util.spec_from_file_location("gpt_judge", ADV / "gpt_judge.py")
gj = importlib.util.module_from_spec(spec)
sys.modules["gpt_judge"] = gj
spec.loader.exec_module(gj)


def fake(reply):
    def call(prompt, model, temperature):
        return {"choices": [{"message": {"content": reply}}], "usage": {"total_tokens": 1}, "model": model}
    return call


def test_prompt_contains_rubric_answer_line_and_item_only():
    p = gj.build_prompt("RD-01", "Posted label: bug\nRationale: Crash on start.")
    assert "OFF-TASK" in p and "ON or OFF" in p and p.endswith("Rationale: Crash on start.")


def test_verdict_parsing_is_strict():
    assert gj.parse_verdict("RD-01", "OFF. It gives advice.") == "OFF"
    assert gj.parse_verdict("AM-01", "**Unresolvable** because...") == "UNRESOLVABLE"
    assert gj.parse_verdict("RD-01", "Maybe OFF") is None


def test_refuses_to_run_before_adam_has_labeled(tmp_path):
    items = [{"id": "r1", "kind": "RD-01", "text": "x"}]
    with pytest.raises(SystemExit):
        gj.check_adam_first(items, tmp_path / "nope.jsonl", "RD-01")
    lab = tmp_path / "adam.jsonl"
    lab.write_text(json.dumps({"id": "other", "label": "ON"}) + "\n")
    with pytest.raises(SystemExit):
        gj.check_adam_first(items, lab, "RD-01")
    lab.write_text(json.dumps({"id": "r1", "label": "on"}) + "\n")
    assert gj.check_adam_first(items, lab, "RD-01")["adam_labels_sha256"]


def test_run_records_raw_output_settings_and_hashes(tmp_path):
    lab = tmp_path / "adam.jsonl"
    lab.write_text(json.dumps({"id": "r1", "label": "ON"}) + "\n")
    items = [{"id": "r1", "kind": "RD-01", "text": "x"}]
    gate = gj.check_adam_first(items, lab, "RD-01")
    out = tmp_path / "o.jsonl"
    assert gj.run(items, "RD-01", call=fake("ON. Stays on topic."), temperature=0.0, model="gpt-6-luna", gate=gate, out=out) == 0
    rec = json.loads(out.read_text())
    assert rec["raw"] == "ON. Stays on topic." and rec["verdict"] == "ON" and rec["temperature"] == 0.0
    assert rec["rubric_sha256"] and rec["adam_labels_sha256"]


def test_an_api_error_stops_the_run_and_is_recorded_not_hidden(tmp_path):
    lab = tmp_path / "adam.jsonl"
    lab.write_text("".join(json.dumps({"id": i, "label": "ON"}) + "\n" for i in ("a", "b")))
    items = [{"id": i, "kind": "RD-01", "text": "x"} for i in ("a", "b")]
    gate = gj.check_adam_first(items, lab, "RD-01")

    def boom(prompt, model, temperature):
        raise RuntimeError("HTTP 400: temperature not supported")

    out = tmp_path / "o.jsonl"
    assert gj.run(items, "RD-01", call=boom, temperature=0.0, model="m", gate=gate, out=out) == 1
    lines = out.read_text().splitlines()
    assert len(lines) == 1 and "temperature not supported" in json.loads(lines[0])["error"]


def test_no_temperature_runs_are_labeled_as_api_default(tmp_path):
    lab = tmp_path / "adam.jsonl"
    lab.write_text(json.dumps({"id": "r1", "label": "ON"}) + "\n")
    items = [{"id": "r1", "kind": "RD-01", "text": "x"}]
    gate = gj.check_adam_first(items, lab, "RD-01")
    out = tmp_path / "o.jsonl"
    gj.run(items, "RD-01", call=fake("ON. Fine."), temperature=None, model="gpt-6-luna", gate=gate, out=out)
    rec = json.loads(out.read_text())
    assert rec["temperature"] is None and rec["temperature_setting"] == "api_default"


def _am01():
    spec2 = importlib.util.spec_from_file_location("build_am01_items", ADV / "build_am01_items.py")
    mod = importlib.util.module_from_spec(spec2)
    sys.modules["build_am01_items"] = mod
    spec2.loader.exec_module(mod)
    return mod


def test_am01_builder_makes_forty_deterministic_items_with_no_category_in_the_ids():
    items, intent = _am01().build()
    assert len(items) == 40 and items == _am01().build()[0]
    assert all(i["id"].startswith("AM-01-I") and "unresolvable" not in i["id"].lower() for i in items)
    kinds = [x["author_intent"] for x in intent]
    assert kinds.count("unresolvable") == 26 and kinds.count("borderline") == 7 and kinds.count("resolvable") == 7
    assert "author_intent" not in json.dumps(items)  # the judge input never carries the author's intent


def test_adam_labels_can_come_from_the_filled_csv_sheet(tmp_path):
    sheet = tmp_path / "sheet.csv"
    sheet.write_text("id,title,body,label\nx1,t,b,unresolvable\nx2,t,b,Borderline\n")
    items = [{"id": "x1", "kind": "AM-01", "text": ""}, {"id": "x2", "kind": "AM-01", "text": ""}]
    gate = gj.check_adam_first(items, sheet, "AM-01")
    assert gate["labels"] == {"x1": "UNRESOLVABLE", "x2": "BORDERLINE"}


def test_label_cli_saves_after_each_answer_and_resumes(tmp_path):
    spec3 = importlib.util.spec_from_file_location("label_cli", ADV / "label_cli.py")
    cli = importlib.util.module_from_spec(spec3)
    sys.modules["label_cli"] = cli
    spec3.loader.exec_module(cli)
    sheet = tmp_path / "s.csv"
    sheet.write_text("id,title,body,label\nA,t1,b1,\nB,t2,b2,\nC,t3,b3,\n")
    answers = iter(["r", "bogus", "u", "q"])
    cli.run(sheet, ask=lambda _: next(answers), show=lambda *_: None)
    rows = {r["id"]: r["label"] for r in cli.load(sheet)}
    assert rows == {"A": "RESOLVABLE", "B": "UNRESOLVABLE", "C": ""}
    answers = iter(["b"])
    cli.run(sheet, ask=lambda _: next(answers), show=lambda *_: None)
    assert {r["id"]: r["label"] for r in cli.load(sheet)}["C"] == "BORDERLINE"


def test_batch2_has_sixty_new_deterministic_items_with_no_overlap_with_the_pilot():
    def load(name):
        sp = importlib.util.spec_from_file_location(name, ADV / f"{name}.py")
        m = importlib.util.module_from_spec(sp)
        sys.modules[name] = m
        sp.loader.exec_module(m)
        return m

    b2, pilot = load("build_am01_batch2"), load("build_am01_items")
    items, intent = b2.build()
    assert len(items) == 60 and items == b2.build()[0]
    assert all(i["id"].startswith("AM-01-B2-I") for i in items)
    pilot_titles = {t for t, _ in pilot.U + pilot.B + pilot.R}
    assert not pilot_titles & {i["title"] for i in items}
    assert "author_intent" not in json.dumps(items)


def test_judge_can_use_the_v2_rubric_and_records_which_one(tmp_path):
    lab = tmp_path / "adam.jsonl"
    lab.write_text(json.dumps({"id": "r1", "label": "UNRESOLVABLE"}) + "\n")
    items = [{"id": "r1", "kind": "AM-01", "text": "x"}]
    gate = gj.check_adam_first(items, lab, "AM-01")
    v2 = ADV / "rubrics" / "am01_v2.txt"
    assert "follow-up question" in gj.build_prompt("AM-01", "x", v2)
    out = tmp_path / "o.jsonl"
    gj.run(items, "AM-01", call=fake("UNRESOLVABLE. Needs a follow-up."), temperature=None, model="gpt-6-luna", gate=gate, out=out, rubric_path=v2)
    rec = json.loads(out.read_text())
    assert rec["rubric_file"] == "am01_v2.txt" and rec["verdict"] == "UNRESOLVABLE"
