"""The quote verifier's compact offset tables give exactly the old results.

The reference below is a private copy of the earlier ``_build_norm``, which kept
the offset tables as Python lists. The current one stores them as 4-byte integer
arrays; every normalised text, offset, match and span must be the same.
"""

from __future__ import annotations

import random
import sys

import pytest

from policy_atlas.core.markup import markup_deletions
from policy_atlas.core.quote_match import (
    _FOLD_MAP,
    _SOFT_HYPHEN,
    BasisText,
    QuoteMatcher,
    build_basis,
    locate_unique_span,
)


def _reference_build_norm(raw_text: str) -> tuple[str, list[int], list[int]]:
    br_end_at: dict[int, int] = {}
    skipped: set[int] = set()
    for start, end, replacement in markup_deletions(raw_text):
        if replacement:
            br_end_at[start] = end
            skipped.update(range(start + 1, end))
        else:
            skipped.update(range(start, end))
    norm: list[str] = []
    raw_start: list[int] = []
    raw_end: list[int] = []
    prev_space = False
    for idx, ch in enumerate(raw_text):
        if idx in skipped or ch == _SOFT_HYPHEN:
            continue
        span_end = br_end_at.get(idx)
        if span_end is not None:
            folded, consumed_end = " ", span_end
        else:
            folded, consumed_end = _FOLD_MAP.get(ch, ch), idx + 1
        if folded.isspace():
            if prev_space:
                raw_end[-1] = consumed_end
                continue
            norm.append(" ")
            raw_start.append(idx)
            raw_end.append(consumed_end)
            prev_space = True
            continue
        prev_space = False
        for folded_char in folded.casefold():
            norm.append(folded_char)
            raw_start.append(idx)
            raw_end.append(idx + 1)
    return "".join(norm), raw_start, raw_end


def _reference_basis(segments: list[tuple[str | None, str]]) -> BasisText:
    built = build_basis(segments)
    normalised, raw_start, raw_end = _reference_build_norm(built.raw_text)
    return BasisText(
        raw_text=built.raw_text,
        normalised=normalised,
        raw_start=raw_start,  # type: ignore[arg-type]
        raw_end=raw_end,  # type: ignore[arg-type]
        segments=built.segments,
    )


_PIECES = [
    "the ", "rate ", "fell ", "after ", "Programme ", "STRASSE ", "Straße ", "ﬃce ", "İstanbul ",
    "**bold** ", "_it_ ", "[link](https://example.org/a.pdf) ", "<b>tag</b> ", "<br>", "<br/>",
    " <br /> ", "­", "  ", "\t\n ", " ", "“quoted” ", "’s ", "–",
    "—", "café ", "café ", "数据 ", "😀 ", "10% ", "# Heading\n", "- item\n",
    "| a | b |\n", "`code` ", "\n\n",
]


def _random_text(rng: random.Random, pieces: int) -> str:
    return "".join(rng.choice(_PIECES) for _ in range(pieces))


def _texts() -> list[str]:
    rng = random.Random(20)
    fixed = [
        "",
        "plain words only",
        "a­b  c\t\nd",
        "line one<br>line two<br/>three",
        "Policy **X** cut costs by _10%_ in year one.",
        "STRASSE and Straße and ﬃ",
        "  leading and trailing  ",
        _random_text(rng, 4000),
    ]
    return fixed + [_random_text(rng, rng.randint(1, 60)) for _ in range(300)]


def _quotes(rng: random.Random, raw: str) -> list[str]:
    quotes = ["", "absent words", "<br>", "**", raw]
    for _ in range(6):
        if not raw:
            break
        start = rng.randrange(len(raw))
        quotes.append(raw[start : start + rng.randint(1, 40)])
    quotes.append(_random_text(rng, 2))
    return quotes


@pytest.mark.slow
def test_compact_tables_match_the_reference_tables_matches_and_spans() -> None:
    rng = random.Random(7)
    for text in _texts():
        cut = len(text) // 2
        cases: list[list[tuple[str | None, str]]] = [
            [("c1", text)],
            [("c1", text[:cut]), ("c2", text[cut:])],
            [(None, text)],
        ]
        for segments in cases:
            new = build_basis(segments)
            old = _reference_basis(segments)
            assert new.normalised == old.normalised
            assert list(new.raw_start) == old.raw_start
            assert list(new.raw_end) == old.raw_end
            new_matcher, old_matcher = QuoteMatcher(new), QuoteMatcher(old)
            for quote in _quotes(rng, text) * 2:
                assert new_matcher.find(quote) == old_matcher.find(quote)
                assert locate_unique_span(new, quote) == locate_unique_span(old, quote)
            for _ in range(5):
                start = rng.randrange(len(new.raw_text) + 1)
                end = rng.randrange(start, len(new.raw_text) + 1)
                assert new.split_interval(start, end) == old.split_interval(start, end)


def _million_char_text(seed: int) -> str:
    rng = random.Random(seed)
    words = ["evidence", "policy", "rate", "fell", "after", "the", "programme", "schools"]
    text = " ".join(rng.choice(words) for _ in range(160_000))
    return text[:1_000_000]


def test_offset_tables_cost_at_most_nine_bytes_per_character() -> None:
    text = _million_char_text(1)
    basis = build_basis([("c1", text)])
    tables = sys.getsizeof(basis.raw_start) + sys.getsizeof(basis.raw_end)
    # Two 4-byte tables. The old list tables cost 16 bytes per character in
    # pointers alone, plus a separate integer object behind most entries.
    assert tables <= 9 * len(text)
    whole = tables + sys.getsizeof(basis.raw_text) + sys.getsizeof(basis.normalised)
    assert whole <= 11 * len(text)
