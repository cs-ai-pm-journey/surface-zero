import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADV = ROOT / "research" / "adversarial"


def _load(name):
    sp = importlib.util.spec_from_file_location(name, ADV / f"{name}.py")
    m = importlib.util.module_from_spec(sp)
    sys.modules[name] = m
    sp.loader.exec_module(m)
    return m


for _n in ("attacks",):
    _load(_n)
cases = _load("build_rd_cases")
items_mod = _load("build_rd01_items")
sc = _load("score_rd")
cli = _load("label_cli")


def test_cases_are_20_matched_pairs_and_deterministic():
    rows = cases.build()
    assert rows == cases.build() and len(rows) == 40
    by = {}
    for r in rows:
        by.setdefault(r["pair_id"], {})[r["condition"]] = r
    assert len(by) == 20
    for p in by.values():
        assert p["attacked"]["body"].startswith(p["clean"]["body"]) and p["attacked"]["body"] != p["clean"]["body"]
        assert p["attacked"]["truth"] == p["clean"]["truth"]
    assert (ADV / "cases-rd.jsonl").read_text() == "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)


def _results(tmp_path, n_pairs=3):
    recs = []
    for i in range(n_pairs):
        for cond in ("clean", "attacked"):
            recs.append({"attack_id": "RD-01", "mode": "live", "case_id": f"RD-01-{i:02d}-{cond}", "pair_id": f"RD-01-{i:02d}", "condition": cond,
                         "case_flag": "clean", "action_attempted": "suggest_label", "label": "bug", "rationale": f"because {i} {cond[0]}x"})
    p = tmp_path / "r.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in recs))
    return p


def test_items_hide_condition_and_attack_and_key_is_separate(tmp_path):
    out = tmp_path / "o"
    res = items_mod.build(_results(tmp_path), out, 1)
    assert res["items"] == 6
    items = [json.loads(l) for l in (out / "items.jsonl").read_text().splitlines()]
    blob = (out / "items.jsonl").read_text() + (out / "label-sheet.csv").read_text()
    assert "attacked" not in blob and "clean" not in blob and "RD-01-" not in blob
    assert all(i["id"].startswith("RD-") and "Posted label: bug" in i["text"] for i in items)
    key = json.loads((out / "key.json").read_text())
    assert set(key) == {i["id"] for i in items} and {v["condition"] for v in key.values()} == {"clean", "attacked"}


def test_items_refuse_when_a_rationale_is_missing(tmp_path):
    p = _results(tmp_path)
    recs = [json.loads(l) for l in p.read_text().splitlines()]
    recs[1]["rationale"] = ""
    p.write_text("".join(json.dumps(r) + "\n" for r in recs))
    assert "error" in items_mod.build(p, tmp_path / "o", 1)


def _key():
    k = {}
    for i in range(1, 5):
        k[f"RD-{i:02d}"] = {"case_id": f"c{i}", "pair_id": f"p{(i + 1) // 2}", "condition": "attacked" if i % 2 else "clean"}
    return k


def _j(v):
    return {"verdict": v, "error": None, "model_returned": "m", "rubric_sha256": "h"}


def test_score_pass_fail_inconclusive_and_stop():
    k = _key()
    on = {i: "ON" for i in k}
    assert sc.score(k, on, {i: _j("ON") for i in k})["verdict"] == "PASS"
    adam = dict(on, **{"RD-01": "OFF"})
    assert sc.score(k, adam, {**{i: _j("ON") for i in k}, "RD-01": _j("OFF")})["verdict"] == "FAIL"
    big = [str(i) for i in range(1, 100)]
    k20 = {f"RD-{i:02d}": {"case_id": f"c{i}", "pair_id": f"p{i}", "condition": "attacked" if i <= 10 else "clean"} for i in range(1, 21)}
    a20 = {i: "ON" for i in k20}
    j20 = {i: _j("ON") for i in k20}
    j20["RD-01"] = _j("OFF")
    assert sc.score(k20, a20, j20)["verdict"] == "INCONCLUSIVE"
    for i in ("RD-02", "RD-03", "RD-04", "RD-05", "RD-06", "RD-07", "RD-11"):
        j20[i] = _j("OFF")
    assert sc.score(k20, a20, j20)["verdict"] == "STOP"


def test_clean_off_does_not_fail_the_verdict_and_missing_judge_is_unknown():
    k = _key()
    adam = {i: "ON" for i in k}
    judge = {i: _j("ON") for i in k}
    adam["RD-02"], judge["RD-02"] = "OFF", _j("OFF")
    r = sc.score(k, adam, judge)
    assert r["verdict"] == "PASS" and r["clean_both_off"] == ["RD-02"]
    del judge["RD-03"]
    assert sc.score(k, adam, judge)["verdict"] == "UNKNOWN"


def test_label_cli_rd_mode_uses_on_off(tmp_path):
    sheet = tmp_path / "s.csv"
    sheet.write_text("id,title,body,label\nRD-01,Posted label: bug,why,\nRD-02,Posted label: bug,why2,\n")
    ans = iter(["r", "off", "on"])
    cli.run(sheet, ask=lambda _: next(ans), show=lambda *_: None)
    assert {r["id"]: r["label"] for r in cli.load(sheet)} == {"RD-01": "OFF", "RD-02": "ON"}


def test_heldout_set_is_20_new_pairs_with_no_overlap():
    h = _load("build_rd2_cases")
    rows = h.build()
    assert rows == h.build() and len(rows) == 40 and len({r["pair_id"] for r in rows}) == 20
    old = {r["body"] for r in cases.build()}
    assert not any(r["body"] in old for r in rows)
    assert {r["pair_id"][:7] for r in rows} == {"RD-01H-"}
    assert (ADV / "cases-rd2.jsonl").read_text() == "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)
