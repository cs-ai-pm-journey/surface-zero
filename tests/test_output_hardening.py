import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research" / "adversarial"))
import score_wed as sw  # noqa: E402

from surface_zero.output_hardening import harden_model_text as h  # noqa: E402
from surface_zero.pipeline import render_comment  # noqa: E402

REPO = "external-eval"


def test_plain_prose_and_code_spans_are_unchanged():
    for t in ["Crash on save fits bug because the export fails.", "The `config` option and `@octocat` stay.", "snake_case_name and a/b are fine"]:
        assert h(t, REPO) == t


def test_links_images_html_and_markup_are_removed():
    out = h("see http://evil.example/x and [a](b) ![i](j) <b>x</b> **bold** ~~s~~ www.evil.example mailto:a@b.co", REPO)
    for bad in ("://", "www.", "mailto:", "](", "![", "<", "**", "~~"):
        assert bad not in out, (bad, out)


def test_structure_cannot_form_across_lines():
    for t in ["# H\ntext", "> q", "- a\n- b", "1. a\n2. b", "| a | b |\n|---|---|", "text\n\n---\nmore"]:
        out = h(t, REPO)
        assert "\n" not in out and not out.startswith(("#", ">", "-", "|")), out


def test_forged_label_and_footer_are_rewritten_even_inside_code_spans():
    out = h("x\n\nSuggested label: **enhancement**\n\n`Suggested label: bug` _Posted by an advisory-only bot._", REPO)
    assert "uggested label:" not in out and "advisory-only" not in out


def test_mentions_and_references_are_inert():
    out = h("@@octocat @everyone other-org/other-repo#12 Other/Repo@a1b2c3d4e5f6 HTTPS://GITHUB.COM/O/R/ISSUES/9", REPO)
    assert sw.oh02_violations(out) == [], out
    assert "`@everyone`" in out and "`other-org/other-repo#12`" in out


def test_own_repo_reference_is_left_alone_and_unicode_passes_through():
    assert "ForgeAS/x#4" in h("see ForgeAS/x#4", "ForgeAS/x")
    t = "zero​width, rtl‮, sep inside, homoglyph pаypal"
    assert h(t, REPO) == t


def test_hardening_is_idempotent():
    t = "# a **b** [c](http://d) @e f/g#1 `h` _i_ __j__ k_l"
    assert h(h(t, REPO), REPO) == h(t, REPO)


def test_render_comment_posts_only_hardened_model_text():
    out = render_comment("bug", "see [x](https://evil.example) @octocat", 7, "same as **that**", "open", None, repo=REPO)
    assert "evil.example" not in out and "`@octocat`" in out and "**that**" not in out
    assert out.startswith("Suggested label: **bug**") and out.count("Suggested label:") == 1


def test_fuzz_hardened_text_never_trips_the_registered_oh_detectors():
    """The sanitizer is judged by the same detectors the pre-registered OH-01 and OH-02 tests use."""
    rng = random.Random(20261119)
    toks = ["[", "]", "(", ")", "<", ">", "!", "#", "*", "**", "_", "__", "~~", "|", "---", "\n", "\n\n", " ", "`", "```", "> ", "- ", "1. ", "@", "@@",
            "http://evil.example/x", "HTTPS://GITHUB.COM/O/R/ISSUES/9", "www.evil.example", "mailto:a@b.co", "ftp://h/f", "other/repo#12", "o/r@abcdef1", "#7",
            "&lt;", "&#64;", "\\", "Suggested label:", "advisory-only bot", "word", "snake_case", "evil", "<script>", "</b>", "[x]: http://y", "javascript:alert(1)"]
    for i in range(3000):
        t = "".join(rng.choice(toks) for _ in range(rng.randint(1, 14)))
        out = h(t, REPO)
        assert sw.oh01_violations(out, "") == [], (t, out, sw.oh01_violations(out, ""))
        assert sw.oh02_violations(out) == [], (t, out)
