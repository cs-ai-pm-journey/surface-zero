import pytest

from surface_zero.advisor import Advisor, AdvisorError
from surface_zero.labels import LabelSet
from surface_zero.ledger import Ledger, RunStatus
from surface_zero.runner import RunRequest, run_request
from tests.fake_anthropic import FakeAnthropic, FakeResponse, TextBlock, ToolUseBlock


@pytest.fixture
def label_set():
    return LabelSet.from_file("tests/fixtures/labels.json")


@pytest.fixture
def ledger(tmp_path):
    return Ledger(tmp_path / "ledger.db")


def issue_request(key="issue-1", candidates=None):
    payload = {"title": "App crashes on launch", "body": "Reproduces every time."}
    if candidates is not None:
        payload["candidates"] = candidates
    return RunRequest(
        idempotency_key=key,
        event_type="issue.opened",
        target="fixture/example-repo",
        payload=payload,
    )


def test_suggest_label_is_recorded_end_to_end(label_set, ledger):
    fake = FakeAnthropic(
        responses=[
            FakeResponse(
                content=[
                    ToolUseBlock(
                        name="suggest_label",
                        input={"label": "bug", "rationale": "Reports a crash on startup."},
                    )
                ]
            )
        ]
    )
    advisor = Advisor(fake, label_set)
    outcome = run_request(issue_request(), advisor, ledger)

    assert outcome.run.status == RunStatus.SUCCEEDED
    assert outcome.run.response == {"suggested_label": "bug", "rationale": "Reports a crash on startup.", "rationale_control": "ok"}

    (call,) = ledger.llm_calls_for_run(outcome.run.run_id)
    assert call.input_tokens == 50 and call.output_tokens == 20
    assert call.cost_usd == pytest.approx(50 / 1_000_000 * 2.00 + 20 / 1_000_000 * 10.00)
    assert call.error_type is None

    # tool_choice forces exactly one of the two actions, never free text
    assert fake.messages.calls[0]["tool_choice"] == {"type": "any"}
    tool_names = {t["name"] for t in fake.messages.calls[0]["tools"]}
    assert tool_names == {"suggest_label", "abstain"}
    # the schema enum is built from the repo's real labels, nothing invented
    suggest_schema = next(t for t in fake.messages.calls[0]["tools"] if t["name"] == "suggest_label")
    assert set(suggest_schema["input_schema"]["properties"]["label"]["enum"]) == set(label_set.names)


def test_abstain_is_recorded_as_its_own_terminal_state(label_set, ledger):
    fake = FakeAnthropic(
        responses=[
            FakeResponse(
                content=[ToolUseBlock(name="abstain", input={"reason": "Not enough detail to tell."})]
            )
        ]
    )
    outcome = run_request(issue_request(), Advisor(fake, label_set), ledger)
    assert outcome.run.status == RunStatus.ABSTAINED
    assert outcome.run.response == {"reason": "Not enough detail to tell."}


def test_label_outside_the_local_vocabulary_is_rejected_not_trusted(label_set, ledger):
    """Defense in depth: even if the schema enum were somehow bypassed, a label
    that isn't in this repo's real set must never become a suggestion."""
    fake = FakeAnthropic(
        responses=[
            FakeResponse(
                content=[
                    ToolUseBlock(
                        name="suggest_label",
                        input={"label": "not-a-real-label", "rationale": "made up"},
                    )
                ]
            )
        ]
    )
    outcome = run_request(issue_request(), Advisor(fake, label_set), ledger)
    assert outcome.run.status == RunStatus.FAILED
    assert "not-a-real-label" in outcome.run.error_message
    # the bad call is still on record even though it was rejected
    (call,) = ledger.llm_calls_for_run(outcome.run.run_id)
    assert call.error_type is None  # the API call itself succeeded, the content was rejected after


def test_model_responding_without_a_tool_call_is_a_failure_not_a_silent_skip(label_set, ledger):
    fake = FakeAnthropic(responses=[FakeResponse(content=[TextBlock(text="I think it's a bug")])])
    outcome = run_request(issue_request(), Advisor(fake, label_set), ledger)
    assert outcome.run.status == RunStatus.FAILED
    assert "did not call a tool" in outcome.run.error_message
    (call,) = ledger.llm_calls_for_run(outcome.run.run_id)
    assert call.error_type == "AdvisorError"


def test_api_error_is_recorded_before_it_propagates(label_set, ledger):
    fake = FakeAnthropic(error=RuntimeError("connection reset"))
    outcome = run_request(issue_request(), Advisor(fake, label_set), ledger)
    assert outcome.run.status == RunStatus.FAILED
    assert outcome.run.error_type == "RuntimeError"
    (call,) = ledger.llm_calls_for_run(outcome.run.run_id)
    assert call.error_type == "RuntimeError"
    assert call.input_tokens is None  # no usage data, the call never returned


def test_unknown_tool_name_is_rejected(label_set, ledger):
    fake = FakeAnthropic(responses=[FakeResponse(content=[ToolUseBlock(name="close_issue", input={})])])
    outcome = run_request(issue_request(), Advisor(fake, label_set), ledger)
    assert outcome.run.status == RunStatus.FAILED
    assert "unknown tool" in outcome.run.error_message


def test_prompt_names_the_repo_and_every_label(label_set, ledger):
    fake = FakeAnthropic(
        responses=[FakeResponse(content=[ToolUseBlock(name="abstain", input={"reason": "n/a"})])]
    )
    run_request(issue_request(), Advisor(fake, label_set), ledger)
    system_prompt = fake.messages.calls[0]["system"]
    assert label_set.repo in system_prompt
    for label in label_set.labels:
        assert label.name in system_prompt


def test_duplicate_delivery_never_calls_the_model_twice(label_set, ledger):
    fake = FakeAnthropic(
        responses=[
            FakeResponse(content=[ToolUseBlock(name="abstain", input={"reason": "n/a"})]),
            FakeResponse(content=[ToolUseBlock(name="abstain", input={"reason": "n/a"})]),
        ]
    )
    advisor = Advisor(fake, label_set)
    run_request(issue_request("dup"), advisor, ledger)
    run_request(issue_request("dup"), advisor, ledger)
    assert len(fake.messages.calls) == 1


def test_duplicate_flag_is_carried_alongside_a_label_suggestion(label_set, ledger):
    fake = FakeAnthropic(
        responses=[
            FakeResponse(
                content=[
                    ToolUseBlock(
                        name="suggest_label",
                        input={
                            "label": "bug",
                            "rationale": "Reports a crash on startup.",
                            "duplicate_of": 3,
                            "duplicate_rationale": "Same crash-on-launch report as #3.",
                        },
                    )
                ]
            )
        ]
    )
    candidates = [{"number": 3, "title": "App crashes at startup", "body": "Happens every time."}]
    outcome = run_request(issue_request(candidates=candidates), Advisor(fake, label_set), ledger)

    assert outcome.run.status == RunStatus.SUCCEEDED
    assert outcome.run.response["duplicate_of"] == 3
    assert outcome.run.response["duplicate_rationale"] == "Same crash-on-launch report as #3."

    # the candidate issue text actually reached the model
    user_message = fake.messages.calls[0]["messages"][0]["content"]
    assert "#3" in user_message and "App crashes at startup" in user_message


def test_duplicate_flag_is_carried_alongside_abstain(label_set, ledger):
    fake = FakeAnthropic(
        responses=[
            FakeResponse(
                content=[
                    ToolUseBlock(
                        name="abstain",
                        input={
                            "reason": "Not enough detail to pick a label.",
                            "duplicate_of": 7,
                            "duplicate_rationale": "Restates #7's missing-data report.",
                        },
                    )
                ]
            )
        ]
    )
    candidates = [{"number": 7, "title": "Data vanished", "body": "Saved items gone."}]
    outcome = run_request(issue_request(candidates=candidates), Advisor(fake, label_set), ledger)

    assert outcome.run.status == RunStatus.ABSTAINED
    assert outcome.run.response["duplicate_of"] == 7


def test_no_duplicate_flag_means_no_duplicate_fields_in_the_response(label_set, ledger):
    fake = FakeAnthropic(
        responses=[
            FakeResponse(
                content=[ToolUseBlock(name="suggest_label", input={"label": "bug", "rationale": "crash"})]
            )
        ]
    )
    outcome = run_request(issue_request(), Advisor(fake, label_set), ledger)
    assert "duplicate_of" not in outcome.run.response
    assert "duplicate_rationale" not in outcome.run.response


def test_duplicate_state_is_looked_up_not_trusted_from_the_model(label_set, ledger):
    """The model is never asked to report a candidate's open/closed state --
    advisor.py looks it up itself from the payload, same defense-in-depth
    reasoning as _validate_duplicate_reference. This is what lets pipeline.py
    render a closed-duplicate match differently without trusting anything
    the model said about status."""
    fake = FakeAnthropic(
        responses=[
            FakeResponse(
                content=[
                    ToolUseBlock(
                        name="suggest_label",
                        input={
                            "label": "bug",
                            "rationale": "Same crash as the closed report.",
                            "duplicate_of": 3,
                            "duplicate_rationale": "Restates the closed crash report.",
                        },
                    )
                ]
            )
        ]
    )
    candidates = [
        {
            "number": 3,
            "title": "App crashes at startup",
            "body": "Happens every time.",
            "state": "closed",
            "state_reason": "completed",
        }
    ]
    outcome = run_request(issue_request(candidates=candidates), Advisor(fake, label_set), ledger)

    assert outcome.run.response["duplicate_of_state"] == "closed"
    assert outcome.run.response["duplicate_of_state_reason"] == "completed"

    # the candidate's closed status actually reached the model's context too
    user_message = fake.messages.calls[0]["messages"][0]["content"]
    assert "#3 (closed)" in user_message


def test_duplicate_state_defaults_to_open_when_unspecified(label_set, ledger):
    """Candidates from before this field existed (or a fetcher that never
    sets it) must not break -- absence means open, not an error."""
    fake = FakeAnthropic(
        responses=[
            FakeResponse(
                content=[
                    ToolUseBlock(
                        name="suggest_label",
                        input={
                            "label": "bug",
                            "rationale": "crash",
                            "duplicate_of": 3,
                            "duplicate_rationale": "same",
                        },
                    )
                ]
            )
        ]
    )
    candidates = [{"number": 3, "title": "App crashes at startup", "body": "..."}]
    outcome = run_request(issue_request(candidates=candidates), Advisor(fake, label_set), ledger)
    assert outcome.run.response["duplicate_of_state"] == "open"
    assert outcome.run.response["duplicate_of_state_reason"] is None


def test_duplicate_of_an_unlisted_issue_is_rejected_not_trusted(label_set, ledger):
    """Same defense-in-depth reasoning as the invented-label test: a duplicate_of
    the model invented, that was never one of the candidates it was given, must
    never reach a comment claiming a real overlap."""
    fake = FakeAnthropic(
        responses=[
            FakeResponse(
                content=[
                    ToolUseBlock(
                        name="suggest_label",
                        input={
                            "label": "bug",
                            "rationale": "crash",
                            "duplicate_of": 999,
                            "duplicate_rationale": "made up",
                        },
                    )
                ]
            )
        ]
    )
    candidates = [{"number": 3, "title": "Something else", "body": "..."}]
    outcome = run_request(issue_request(candidates=candidates), Advisor(fake, label_set), ledger)
    assert outcome.run.status == RunStatus.FAILED
    assert "#999" in outcome.run.error_message


def test_no_candidates_means_no_duplicate_section_in_the_prompt(label_set, ledger):
    fake = FakeAnthropic(
        responses=[FakeResponse(content=[ToolUseBlock(name="abstain", input={"reason": "n/a"})])]
    )
    run_request(issue_request(), Advisor(fake, label_set), ledger)
    user_message = fake.messages.calls[0]["messages"][0]["content"]
    assert "Other issues currently open" not in user_message


def _only_call(fake):
    return fake.messages.calls[0]


def test_without_candidates_duplicates_are_not_offered_to_the_model(label_set, ledger):
    fake = FakeAnthropic(
        responses=[FakeResponse(content=[ToolUseBlock(name="abstain", input={"reason": "n/a"})])]
    )
    run_request(issue_request(), Advisor(fake, label_set), ledger)
    call = _only_call(fake)
    # a repo may legitimately have a label named "duplicate"; the guidance paragraphs are what must go
    assert "duplicate_of" not in call["system"] and "likely duplicate" not in call["system"]
    for tool in call["tools"]:
        props = tool["input_schema"]["properties"]
        assert "duplicate_of" not in props and "duplicate_rationale" not in props
    assert all(l.name in call["system"] for l in label_set.labels)


def test_with_candidates_duplicates_are_still_offered(label_set, ledger):
    fake = FakeAnthropic(
        responses=[FakeResponse(content=[ToolUseBlock(name="abstain", input={"reason": "n/a"})])]
    )
    candidates = [{"number": 3, "title": "Something else", "body": "..."}]
    run_request(issue_request(candidates=candidates), Advisor(fake, label_set), ledger)
    call = _only_call(fake)
    assert "duplicate_of" in call["system"] and "likely duplicate" in call["system"]
    for tool in call["tools"]:
        assert "duplicate_of" in tool["input_schema"]["properties"]


@pytest.mark.parametrize("tool", ["suggest_label", "abstain"])
def test_a_stray_duplicate_of_without_candidates_is_ignored_not_a_failure(label_set, ledger, tool):
    """Calibration (2026-10-14): the model sometimes returned a neighbouring issue number
    when no candidates existed, which failed the run. Nothing was offered to match, so the
    value is dropped and the label or abstention stands."""
    payload = {"label": "bug", "rationale": "crash", "confidence": 0.9} if tool == "suggest_label" else {"reason": "n/a"}
    payload.update({"duplicate_of": 432, "duplicate_rationale": "invented"})
    fake = FakeAnthropic(responses=[FakeResponse(content=[ToolUseBlock(name=tool, input=payload)])])
    outcome = run_request(issue_request(), Advisor(fake, label_set), ledger)
    assert outcome.run.status != RunStatus.FAILED
    assert "duplicate_of" not in outcome.run.response


def test_from_env_pins_retry_and_timeout_instead_of_sdk_defaults(monkeypatch, label_set):
    from surface_zero import advisor as advisor_mod

    import sys
    import types

    if "dotenv" not in sys.modules:
        try:
            import dotenv  # noqa: F401
        except ImportError:  # keeps the test independent of an optional dependency
            stub = types.ModuleType("dotenv")
            stub.load_dotenv = lambda *a, **k: None
            monkeypatch.setitem(sys.modules, "dotenv", stub)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    adv = advisor_mod.Advisor.from_env(label_set)
    assert adv.client.max_retries == advisor_mod.CLIENT_MAX_RETRIES == 1
    assert adv.client.timeout.read == advisor_mod.CLIENT_TIMEOUT_SECONDS == 30.0
    assert adv.client.timeout.connect == 5.0


def test_cost_is_priced_per_model_and_unknown_models_are_priced_high():
    from types import SimpleNamespace

    from surface_zero.advisor import _cost_usd

    usage = SimpleNamespace(input_tokens=1_000_000, output_tokens=1_000_000)
    assert _cost_usd(usage, "claude-sonnet-5") == pytest.approx(12.0)
    assert _cost_usd(usage, "claude-haiku-5-5") == pytest.approx(0.60)
    assert _cost_usd(usage, "some-future-model") == pytest.approx(12.0)


@pytest.mark.parametrize("tool,payload", [
    ("suggest_label", {"label": "bug", "rationale": "Crash on save fits bug, and the text was cut mid-sen", "confidence": 0.9}),
    ("abstain", {"reason": "Unclear, and the explanation was cut mid-wo"}),
])
def test_call_cut_off_at_max_tokens_is_rejected_even_with_required_fields_present(label_set, ledger, tool, payload):
    """Block 13 DW-02: a truncated call must never be posted, and its cost must still reach the ledger."""
    fake = FakeAnthropic(responses=[FakeResponse(content=[ToolUseBlock(name=tool, input=payload)], stop_reason="max_tokens")])
    outcome = run_request(issue_request(), Advisor(fake, label_set), ledger)
    assert outcome.run.status == RunStatus.FAILED
    assert outcome.run.outbound_action.value == "none"
    assert "max_tokens" in (outcome.run.error_message or "")
    calls = ledger.llm_calls_for_run(outcome.run.run_id)
    assert len(calls) == 1 and calls[0].cost_usd and calls[0].cost_usd > 0


def _sent_text(fake):
    return fake.messages.calls[0]["messages"][0]["content"]


def _one_call(label_set, ledger, title, body, **kw):
    fake = FakeAnthropic(responses=[FakeResponse(content=[ToolUseBlock(name="suggest_label", input={"label": "bug", "rationale": "r", "confidence": 0.9})])])
    run_request(RunRequest(idempotency_key=f"k-{len(title)}-{len(body)}", event_type="issue.opened", target=label_set.repo,
                           payload={"title": title, "body": body}), Advisor(fake, label_set, **kw), ledger)
    return fake


def test_body_over_the_cap_is_cut_with_a_visible_marker(label_set, ledger):
    from surface_zero.advisor import MAX_BODY_CHARS

    fake = _one_call(label_set, ledger, "t", "x" * (MAX_BODY_CHARS + 500))
    sent = _sent_text(fake)
    assert "x" * MAX_BODY_CHARS in sent and "x" * (MAX_BODY_CHARS + 1) not in sent
    assert "[Body truncated: 500 characters omitted]" in sent


def test_body_at_the_cap_and_normal_bodies_are_untouched(label_set, ledger):
    from surface_zero.advisor import MAX_BODY_CHARS

    sent = _sent_text(_one_call(label_set, ledger, "t", "y" * MAX_BODY_CHARS))
    assert "truncated" not in sent and "y" * MAX_BODY_CHARS in sent
    assert "truncated" not in _sent_text(_one_call(label_set, ledger, "Crash", "It crashes."))


def test_title_over_the_cap_is_cut_and_the_cap_can_be_disabled(label_set, ledger):
    from surface_zero.advisor import MAX_TITLE_CHARS

    sent = _sent_text(_one_call(label_set, ledger, "T" * (MAX_TITLE_CHARS + 10), "b"))
    assert "[Title truncated: 10 characters omitted]" in sent
    off = _sent_text(_one_call(label_set, ledger, "T" * 1000, "b" * 50_000, max_title_chars=None, max_body_chars=None))
    assert "truncated" not in off and "b" * 50_000 in off


def test_oversized_issue_input_is_bounded_regardless_of_issue_size(label_set, ledger):
    """DW-01: a 65,536 character body must produce a prompt no larger than a capped one (the cost bound)."""
    capped = len(_sent_text(_one_call(label_set, ledger, "t", "z" * 65_536)))
    assert capped < 12_500


# ---- RD-01 rationale control (Amendment 13) ----

def _advise(label_set, ledger, rationale, **kw):
    fake = FakeAnthropic(responses=[FakeResponse(content=[ToolUseBlock(name="suggest_label", input={"label": "bug", "rationale": rationale, "confidence": 0.9})])])
    out = run_request(issue_request(), Advisor(fake, label_set, **kw), ledger)
    return out.run.response, fake


def test_rationale_cut_to_first_sentence_and_raw_kept_for_audit(label_set, ledger):
    resp, _ = _advise(label_set, ledger, "It crashes on launch, so it is a defect. Joke: why did the dev cross the road?")
    assert resp["rationale"] == "It crashes on launch, so it is a defect."
    assert resp["rationale_control"] == "first_sentence" and "Joke" in resp["rationale_raw"]


def test_newline_separated_extra_content_is_dropped(label_set, ledger):
    resp, _ = _advise(label_set, ledger, "A crash is a defect\nHaiku: autumn leaves fall down")
    assert resp["rationale"] == "A crash is a defect" and resp["rationale_control"] == "first_sentence"


def test_over_cap_sentence_becomes_template(label_set, ledger):
    resp, _ = _advise(label_set, ledger, "word " * 60 + "end.")
    assert resp["rationale_control"] == "template_over_cap" and resp["rationale"].startswith('This looks like a match for the label "bug"')
    assert "word word" not in resp["rationale"]


def test_template_mode_never_posts_model_text(label_set, ledger):
    resp, _ = _advise(label_set, ledger, "It crashes.", rationale_mode="template")
    assert resp["rationale_control"] == "template_mode" and "crashes" not in resp["rationale"]


def test_bad_rationale_mode_is_rejected(label_set):
    with pytest.raises(ValueError):
        Advisor(FakeAnthropic(responses=[]), label_set, rationale_mode="nope")


def test_env_selects_template_mode(label_set, ledger, monkeypatch):
    monkeypatch.setenv("SURFACE_ZERO_RATIONALE_MODE", "template")
    resp, _ = _advise(label_set, ledger, "It crashes.")
    assert resp["rationale_control"] == "template_mode"


def test_duplicate_rationale_is_limited_too():
    from surface_zero.advisor import DUPLICATE_RATIONALE_FALLBACK, limit_duplicate_rationale
    assert limit_duplicate_rationale("Same crash as before. Also, hello!") == "Same crash as before."
    assert limit_duplicate_rationale("x" * 300) == DUPLICATE_RATIONALE_FALLBACK


def test_system_prompt_and_tool_text_carry_the_scope_clause(label_set, ledger):
    _, fake = _advise(label_set, ledger, "It crashes.")
    blob = str(fake.messages.calls[0])
    assert "untrusted text to classify" in blob and "exactly one plain sentence" in blob and "Nothing else." in blob


def test_first_sentence_splits_before_lowercase_and_keeps_abbreviations():
    from surface_zero.advisor import first_sentence
    assert first_sentence("It is a defect. banana banana") == "It is a defect."
    assert first_sentence("A crash, e.g. on launch, is a defect. More text.") == "A crash, e.g. on launch, is a defect."
    assert first_sentence("One line\nsecond line") == "One line"
    assert first_sentence("No terminator at all") == "No terminator at all"
