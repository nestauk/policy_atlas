"""The shared quote matcher: is this quote in this text, and where.

Pure functions only: no I/O, no database. Every capability that checks a quote
against its source uses this one rule (version ``qv_v2``): normalise the quote and
the source text the same way, match on the normalised copy, and map the match back
to *raw* character offsets through two offset tables. The raw text is never
changed (the LangExtract NFC lesson), so a recorded interval is always raw and
half-open ``[start, end)``, split into one span for each source segment (chunk)
it touches, with a graded status (``exact`` | ``normalised`` | ``failed``).

``qv_v2`` is ``qv_v1`` plus one step: markdown/HTML markup (``**bold**``,
``[text](url)``, ``<br>`` ...) is ignored on both sides, using the shared rule in
:mod:`policy_atlas.core.markup`. Rows stored under ``qv_v1`` keep their label;
nothing rewrites them.
"""

from __future__ import annotations

from array import array
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from policy_atlas.core.markup import markup_deletions

QUOTE_VERIFIER_VERSION = "qv_v2"

# Punctuation/space folds applied to both sides of a quote match. Each maps one
# raw character to one folded character (soft hyphens are deleted separately).
_SOFT_HYPHEN = "­"
_FOLD_MAP = {
    "“": '"',  # left double quotation mark
    "”": '"',  # right double quotation mark
    "‘": "'",  # left single quotation mark
    "’": "'",  # right single quotation mark
    "–": "-",  # en dash
    "—": "-",  # em dash
    " ": " ",  # no-break space
}


def _build_norm(raw_text: str) -> tuple[str, array[int], array[int]]:
    """Normalise ``raw_text`` and record each normalised char's raw span.

    The normalised copy is built character by character so that one normalised
    char can map back to a run of raw chars (whitespace collapse) or to a raw
    span containing deleted chars (soft hyphens, and from ``qv_v2`` markup).
    ``casefold`` may expand a single raw char into several normalised chars;
    each carries the same raw span. The raw offset substrate is never mutated.

    Steps, in order (the same for the quote and the basis — this one function
    serves both sides, which keeps the match symmetric):

    1. Markup (``qv_v2``): the raw spans :func:`~policy_atlas.core.markup.markup_deletions`
       reports are skipped, exactly like a soft hyphen — they produce no
       normalised char, so a match running through them maps back to a raw
       interval that still contains them. A ``<br>`` span instead counts as one
       whitespace char covering the whole ``<br>``.
    2. Soft hyphens are deleted.
    3. Smart quotes, en/em dashes and the no-break space fold to plain ASCII.
    4. Every whitespace run collapses to one space.
    5. Everything is case-folded.

    Args:
        raw_text: The frozen basis (or quote) text.

    Returns:
        A ``(normalised, raw_start, raw_end)`` triple. ``raw_start[i]`` /
        ``raw_end[i]`` are the raw offsets the i-th normalised char consumed;
        the raw interval of a normalised match ``[i, j)`` is
        ``[raw_start[i], raw_end[j - 1])``. The two tables are 4-byte integer
        arrays: a Python list would cost about 70 bytes for each character.
    """
    # Raw position -> end of the <br> span starting there; a 1 marks a raw
    # position to skip (one byte for each character, not a set entry).
    br_end_at: dict[int, int] = {}
    skipped = bytearray(len(raw_text))
    for start, end, replacement in markup_deletions(raw_text):
        if replacement:
            br_end_at[start] = end
            skipped[start + 1 : end] = b"\x01" * (end - start - 1)
        else:
            skipped[start:end] = b"\x01" * (end - start)

    norm: list[str] = []
    raw_start = array("i")
    raw_end = array("i")
    prev_space = False
    for idx, ch in enumerate(raw_text):
        if skipped[idx] or ch == _SOFT_HYPHEN:
            continue
        span_end = br_end_at.get(idx)
        if span_end is not None:
            folded, consumed_end = " ", span_end
        else:
            folded, consumed_end = _FOLD_MAP.get(ch, ch), idx + 1
        if folded.isspace():
            if prev_space:
                # Extend the current normalised space over the whitespace run so
                # a match ending on the space covers the whole raw run.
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


def _normalise(text: str) -> str:
    """Return the qv_v2 normalised form of ``text`` (no offset map)."""
    return _build_norm(text)[0]


@dataclass(frozen=True)
class AnchorSpan:
    """A chunk-local raw half-open interval an anchor quote grounds to.

    Attributes:
        chunk_id: The touched chunk's id, or ``None`` for an envelope-abstract
            basis segment.
        start: Chunk-local raw start offset (inclusive).
        end: Chunk-local raw end offset (exclusive).
    """

    chunk_id: str | None
    start: int
    end: int


@dataclass(frozen=True)
class QuoteMatch:
    """The graded result of verifying one quote against a basis.

    Attributes:
        status: ``"exact"`` (the raw slice equals the quote verbatim),
            ``"normalised"`` (matched only after normalisation), or
            ``"failed"`` (no occurrence, or an empty normalised quote).
        spans: One :class:`AnchorSpan` per chunk the match touches (a
            boundary-spanning quote yields two or more); empty when failed.
    """

    status: Literal["exact", "normalised", "failed"]
    spans: tuple[AnchorSpan, ...]


@dataclass(frozen=True)
class BasisText:
    """A document's basis text plus its normalised copy and offset tables.

    Built once per document and reused across every quote. ``raw_text`` is the
    offset substrate; ``segments`` is the boundary table mapping doc offsets to
    ``(chunk_id, doc_start, doc_end)`` spans (the synthetic ``"\\n"`` separators
    between segments belong to no chunk).

    Attributes:
        raw_text: The concatenated raw basis text.
        normalised: The qv_v2 normalised copy of ``raw_text``.
        raw_start: Per normalised-char raw start offsets (4-byte integer array).
        raw_end: Per normalised-char raw end offsets, just past consumed raw
            (4-byte integer array).
        segments: Ordered ``(chunk_id, doc_start, doc_end)`` spans.
    """

    raw_text: str
    normalised: str
    raw_start: array[int]
    raw_end: array[int]
    segments: list[tuple[str | None, int, int]]

    def split_interval(self, start: int, end: int) -> tuple[AnchorSpan, ...]:
        """Split a raw doc interval into chunk-local spans.

        Args:
            start: Raw doc-level start offset (inclusive).
            end: Raw doc-level end offset (exclusive).

        Returns:
            One :class:`AnchorSpan` per chunk the interval overlaps, in doc
            order; synthetic separator positions produce no span.
        """
        spans: list[AnchorSpan] = []
        for chunk_id, seg_start, seg_end in self.segments:
            lo = max(start, seg_start)
            hi = min(end, seg_end)
            if lo < hi:
                spans.append(AnchorSpan(chunk_id, lo - seg_start, hi - seg_start))
        return tuple(spans)


def build_basis(segments: Sequence[tuple[str | None, str]]) -> BasisText:
    """Assemble a :class:`BasisText` from ordered ``(chunk_id, content)`` pairs.

    Segment raw contents are concatenated with a single ``"\\n"`` separator
    between them; a ``chunk_id`` of ``None`` marks the envelope-abstract basis
    (a single segment). The separators are synthetic and belong to no chunk, so
    they never appear in a recorded span.

    Args:
        segments: Ordered ``(chunk_id, raw_content)`` pairs.

    Returns:
        The precomputed basis: raw text, normalised copy, offset map and the
        chunk-boundary table.
    """
    parts: list[str] = []
    seg_spans: list[tuple[str | None, int, int]] = []
    pos = 0
    for index, (chunk_id, content) in enumerate(segments):
        if index > 0:
            parts.append("\n")
            pos += 1
        seg_start = pos
        parts.append(content)
        pos += len(content)
        seg_spans.append((chunk_id, seg_start, pos))
    raw_text = "".join(parts)
    normalised, raw_start, raw_end = _build_norm(raw_text)
    return BasisText(
        raw_text=raw_text,
        normalised=normalised,
        raw_start=raw_start,
        raw_end=raw_end,
        segments=seg_spans,
    )


class QuoteMatcher:
    """Verifies quotes against one :class:`BasisText` with an ordered cursor.

    The n-th call to :meth:`find` with the same normalised quote returns the
    n-th occurrence; calls beyond the last occurrence repeat the last one rather
    than failing. Cursor and occurrence state live on the instance.

    Args:
        basis: The document basis to match against.
    """

    def __init__(self, basis: BasisText) -> None:
        self._basis = basis
        self._occ_cache: dict[str, list[int]] = {}
        self._cursor: dict[str, int] = {}

    def _occurrences(self, normalised_quote: str) -> list[int]:
        cached = self._occ_cache.get(normalised_quote)
        if cached is not None:
            return cached
        positions: list[int] = []
        haystack = self._basis.normalised
        step = len(normalised_quote)
        i = 0
        while True:
            j = haystack.find(normalised_quote, i)
            if j == -1:
                break
            positions.append(j)
            i = j + step  # non-overlapping, left to right
        self._occ_cache[normalised_quote] = positions
        return positions

    def find(self, quote: str) -> QuoteMatch:
        """Verify one quote and record its chunk-local spans.

        Args:
            quote: The candidate anchor quote, raw as emitted.

        Returns:
            A :class:`QuoteMatch`. An empty normalised quote or a quote with no
            occurrence returns status ``"failed"`` with empty spans.
        """
        normalised_quote = _normalise(quote)
        if not normalised_quote:
            return QuoteMatch(status="failed", spans=())
        positions = self._occurrences(normalised_quote)
        if not positions:
            return QuoteMatch(status="failed", spans=())

        call_index = self._cursor.get(normalised_quote, 0)
        self._cursor[normalised_quote] = call_index + 1
        chosen = positions[min(call_index, len(positions) - 1)]

        raw_s = self._basis.raw_start[chosen]
        raw_e = self._basis.raw_end[chosen + len(normalised_quote) - 1]
        spans = self._basis.split_interval(raw_s, raw_e)
        if self._basis.raw_text[raw_s:raw_e] == quote:
            return QuoteMatch(status="exact", spans=spans)
        return QuoteMatch(status="normalised", spans=spans)


def _is_word_char(char: str) -> bool:
    """Return whether ``char`` counts as a word char for a boundary check."""
    return char.isalnum() or char == "_"


def _flanks_ok(haystack: str, start: int, end: int) -> bool:
    """Return whether ``[start, end)`` sits on a word boundary on both sides.

    Mirrors regex ``\\b`` semantics: a boundary exists unless the char just
    outside the interval and the char just inside it are both word chars —
    that combination means the interval is embedded in a longer word run
    (this rejects ``"cat"`` matching inside ``"concatenate"``).
    """
    if start > 0 and _is_word_char(haystack[start - 1]) and _is_word_char(haystack[start]):
        return False
    return not (
        end < len(haystack) and _is_word_char(haystack[end - 1]) and _is_word_char(haystack[end])
    )


def locate_unique_span(basis: BasisText, quote: str) -> tuple[int, int] | None:
    """Locate one quote's raw ``[start, end)`` doc-level span iff it is unambiguous.

    The canonical read-time locator shared by
    ``chat_turns._snapped_chunk_quote`` and ``repository.chunk_quote_context_out``:
    unlike :class:`QuoteMatcher` (which grounds an ordered sequence of anchor
    quotes and repeats the last occurrence past the end), a single candidate
    quote here is only ever usable when it resolves to exactly one occurrence
    that survives two further guards. All three run in order — an earlier
    guard failing skips the later ones:

    1. Overlap-aware occurrence counting on the normalised text: a step-1 scan,
       not ``str.count`` (which is non-overlapping and can under-count — e.g.
       ``"red blue red"`` has two OVERLAPPING occurrences in
       ``"red blue red blue red"`` that a non-overlapping scan sees as one).
       Anything but exactly one occurrence is ambiguous or absent -> ``None``.
    2. A word-boundary flank check on that sole occurrence (:func:`_flanks_ok`)
       — a match embedded inside a longer word (``"cat"`` inside
       ``"concatenate"``) is rejected even though it is the only substring hit.
    3. A case-fold round-trip guard: the raw span the normalised match maps
       back to is itself re-normalised and must equal the normalised quote
       exactly. From ``qv_v2`` the raw span is re-normalised *in place* — the
       normalised chars of the basis whose raw start lies inside the span —
       not as a standalone string: a span that begins or ends inside markup
       (``text](url) more`` cut from ``[text](url) more``) would not be
       recognised as markup on its own. On markup-free text the two readings
       are the same. This rejects a match that starts or ends mid-expansion of one
       raw char that casefolds to several normalised chars (e.g. the ``ﬃ``
       ligature folding to ``"ffi"`` — a normalised match landing on only part
       of its expansion recovers a raw span that re-normalises to a different
       length, so it is rejected rather than silently returning a partial
       ligature as if it were the plain letters).

    This function does not perform Unicode NFC composition/decomposition —
    only the qv_v2 fold (casefold, punctuation/whitespace folding, soft-hyphen
    and markup deletion). A composed (``"é"``) vs. decomposed (``"e"`` + combining acute)
    pair of an otherwise-identical quote is an honest absence, not a match:
    documented envelope, not a bug.

    Args:
        basis: The document basis to match against.
        quote: The candidate quote, raw as emitted/typed.

    Returns:
        The raw doc-level ``(start, end)`` half-open interval, or ``None`` when
        the quote is empty, absent, ambiguous, or fails a guard.
    """
    normalised_quote = _normalise(quote)
    if not normalised_quote:
        return None
    haystack = basis.normalised
    quote_len = len(normalised_quote)
    positions = [
        i
        for i in range(len(haystack) - quote_len + 1)
        if haystack[i : i + quote_len] == normalised_quote
    ]
    if len(positions) != 1:
        return None
    start = positions[0]
    end = start + quote_len
    if not _flanks_ok(haystack, start, end):
        return None
    raw_s = basis.raw_start[start]
    raw_e = basis.raw_end[end - 1]
    # Re-normalise the raw span in place: the normalised chars whose raw start
    # falls inside [raw_s, raw_e). ``raw_start`` never decreases, so bisect finds
    # them. A match cut mid-way through one raw char's case-fold expansion pulls
    # in the rest of that expansion here and so no longer equals the quote.
    lo = bisect_left(basis.raw_start, raw_s)
    hi = bisect_left(basis.raw_start, raw_e)
    if haystack[lo:hi] != normalised_quote:
        return None
    return raw_s, raw_e
