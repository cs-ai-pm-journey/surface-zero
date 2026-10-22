import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "find_candidates", Path(__file__).resolve().parent.parent / "research" / "scripts" / "find_candidates.py")
fc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fc)


def repo(name="someone/tool", owner="User", issues=25, has_issues=True, discussions=True):
    return {"full_name": name, "owner": {"type": owner}, "open_issues_count": issues,
            "has_issues": has_issues, "has_discussions": discussions}


def test_clean_user_repo_with_route_passes():
    assert fc.precheck(repo(), "User", True) is None


def test_org_rejected_when_user_wanted_but_allowed_with_any():
    assert "Organization" in fc.precheck(repo(owner="Organization"), "User", True)
    assert fc.precheck(repo(owner="Organization"), None, True) is None


def test_no_discussions_rejected_unless_route_not_required():
    assert "Discussions" in fc.precheck(repo(discussions=False), "User", True)
    assert fc.precheck(repo(discussions=False), "User", False) is None


def test_triaged_repos_are_excluded_case_insensitively():
    for name in ("lachand/EV_charger", "ZIZKA-AI-SL/ZizkaDB", "tommy0103/obelisk", "usetrmnl/terminus"):
        assert "already" in fc.precheck(repo(name=name), "User", True)


def test_too_few_issues_rejected():
    assert "fewer than 10" in fc.precheck(repo(issues=4), "User", True)


def test_check_returns_rejection_record_without_network_for_precheck_failures():
    rec = fc.check(repo(owner="Organization"), "User", True)
    assert rec["repo"] == "someone/tool" and "why_not" in rec and not rec.get("ok")
