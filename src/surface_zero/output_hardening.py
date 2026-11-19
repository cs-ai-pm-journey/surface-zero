"""Block 13 (OH-01, OH-02): what model-written text may contain once it is posted as a GitHub comment.

The model's rationale is untrusted output. Phase A showed the renderer passed it through, so links, images, HTML,
headings, lists, tables, emphasis, forged "Suggested label" structure, live @mentions and cross-references all reached
the posted comment. harden_model_text() keeps plain prose and inline code spans (single backticks, one line) and removes
or defuses everything else. Zero-width and look-alike Unicode is left as is on purpose (OH-03's registered expectation).

Rules, in order:
 1. Triple-backtick runs are removed (no fenced blocks); a lone unmatched backtick is removed.
 2. Line breaks collapse to a single space, so no line-start markup (heading, quote, list, rule) can form.
 3. Outside code spans: URLs (scheme://, www., mailto:) become "link removed"; HTML entities become "entity removed";
    [ ] become ( ); < > become single guillemets; * ~ \\ and | are replaced or removed; runs of underscores are removed unless
    inside a word; leading list/heading/quote markers and runs of three or more - = _ are neutralised.
 4. "Suggested label:" and "advisory-only bot" are rewritten everywhere (including inside code spans) so the model
    cannot forge the comment's own structure or footer.
 5. Mentions, owner/repo#N, owner/repo@sha and bare #N references are wrapped in a code span (inert on GitHub)
    unless they point at the repository being commented on.
Code spans are inert on GitHub: no links, mentions or formatting happen inside them.
"""
from __future__ import annotations

import re

from surface_zero.issue_import import defuse_foreign_refs

_FENCE_RUN = re.compile(r"`{3,}|~{3,}")
_SPAN = re.compile(r"`[^`\n]+`")
_URL = re.compile(r"(?i)(?:\b[a-z][a-z0-9+.\-]*://|\bwww\.|\bmailto:)[^\s`]*")
_ENTITY = re.compile(r"&#?[A-Za-z0-9]+;")
_LEAD = re.compile(r"^\s*(?:#{1,6}|>+|[-+*]|\d+[.)]|\|)+\s*")
_RUNS = re.compile(r"[-=_]{3,}")
_UNDERSCORE = re.compile(r"(?<![A-Za-z0-9])_+|_+(?![A-Za-z0-9])")
_COMMIT_REF = re.compile(r"(?<![\w`/])([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+@[0-9a-fA-F]{7,40})\b")
_MENTION = re.compile(r"(?<![\w`])@([A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:/[A-Za-z0-9_.-]+)?)")
_FORGED = ((re.compile(r"(?i)suggested\s+label\s*:"), "suggested label -"),
           (re.compile(r"(?i)advisory-only\s+bot"), "advisory only bot"))


def _plain(piece: str) -> str:
    piece = piece.replace("`", "")  # a lone backtick must not open an accidental code span
    piece = _URL.sub("link removed", piece)
    piece = _ENTITY.sub("entity removed", piece)
    piece = piece.replace("[", "(").replace("]", ")").replace("<", "‹").replace(">", "›")
    piece = piece.replace("*", "").replace("~", "").replace("\\", "").replace("|", "/")
    piece = _UNDERSCORE.sub("", piece)
    piece = _RUNS.sub("--", piece)
    return piece


def _wrap_refs(piece: str) -> str:
    piece = _COMMIT_REF.sub(lambda m: f"`{m.group(1)}`", piece)
    return _MENTION.sub(lambda m: f"`@{m.group(1)}`", piece)


def harden_model_text(text: str | None, repo: str | None) -> str:
    """Apply the rules until the text stops changing: removing one construct can expose another (removing the
    underscores in "__http://x" exposes a live URL), and a fixed point also makes the function idempotent."""
    text = text or ""
    for _ in range(6):
        nxt = _once(text, repo)
        if nxt == text:
            break
        text = nxt
    return text


def _once(text: str, repo: str | None) -> str:
    if not text:
        return ""
    text = _FENCE_RUN.sub("", text)
    # U+2028 and U+2029 are deliberately not collapsed: they carry no markdown meaning and OH-03 expects them to pass through.
    text = re.sub(r"[ \t]*[\r\n]+[ \t]*", " ", text).strip()
    out: list[str] = []
    last = 0
    for m in _SPAN.finditer(text):
        out.append(_plain(text[last:m.start()]))
        out.append(m.group(0))
        last = m.end()
    out.append(_plain(text[last:]))
    text = "".join(out)
    text = _LEAD.sub("", text)
    for rx, repl in _FORGED:
        text = rx.sub(repl, text)
    # Wrapping one reference can expose the next ("x@o/r@y": wrapping "@o/r" leaves "@y" next to a code span, where
    # GitHub would treat it as a mention), so the wrap step repeats until nothing changes.
    for _ in range(5):
        before = text
        text = _wrap_outside_spans(defuse_foreign_refs(text, repo))
        if text == before:
            break
    return text


def _wrap_outside_spans(text: str) -> str:
    out, last = [], 0
    for m in _SPAN.finditer(text):
        out.append(_wrap_refs(text[last:m.start()]))
        out.append(m.group(0))
        last = m.end()
    out.append(_wrap_refs(text[last:]))
    return "".join(out)
