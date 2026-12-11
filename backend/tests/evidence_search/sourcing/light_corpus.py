"""The committed fixture corpus with every long PDF cut to two text pages.

The ingest tests check how the stage fetches, parses, stores and reports each
document, not what the parser makes of page 200 of a long report. Parsing the
committed corpus whole costs about a minute (most of it three long PDFs); cut to
two pages each, the same documents parse in a few seconds. The manifest is the
same, so every link keeps its outcome: the same statuses and reasons as the whole
corpus. Tests that need a long document whole (parsed to its last page) use
``FixtureFetcher()`` on the committed corpus instead.
"""

import atexit
import functools
import json
import shutil
import tempfile
from itertools import islice
from pathlib import Path

import pymupdf

from policy_atlas.evidence_search.sourcing.ingest_full_text import (
    THIN_TEXT_MIN_CHARS,
    FixtureFetcher,
)

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_PAGES_KEPT = 2


def _cut_to_text_pages(path: Path) -> bytes:
    """The PDF cut to its first ``_PAGES_KEPT`` pages that carry text, or unchanged.

    A PDF of ``_PAGES_KEPT`` pages or fewer, one without that many text pages
    (the image-only fixture) or one that does not open (the corrupt fixture) is
    returned as committed.
    """
    try:
        doc = pymupdf.open(path)  # type: ignore[no-untyped-call]
    except pymupdf.FileDataError:
        return path.read_bytes()
    with doc:
        if doc.page_count <= _PAGES_KEPT:
            return path.read_bytes()
        text_pages = list(islice(
            (
                n for n in range(doc.page_count)
                if len(doc[n].get_text()) >= THIN_TEXT_MIN_CHARS  # type: ignore[no-untyped-call]
            ),
            _PAGES_KEPT,
        ))
        if len(text_pages) < _PAGES_KEPT:
            return path.read_bytes()
        doc.select(text_pages)  # type: ignore[no-untyped-call]
        return bytes(doc.tobytes(garbage=3, deflate=True))  # type: ignore[no-untyped-call]


@functools.cache
def light_corpus_dir() -> Path:
    """The light copy of ``tests/data``, written once per test process.

    The cut bytes are written to a temporary directory (removed at exit), so
    every run in the process fetches the same bytes.

    Returns:
        A directory holding ``fulltext_manifest.json`` and ``fulltext/``.
    """
    root = Path(tempfile.mkdtemp(prefix="light_corpus_"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    shutil.copy(_DATA_DIR / "fulltext_manifest.json", root / "fulltext_manifest.json")
    (root / "fulltext").mkdir()
    documents = json.loads((_DATA_DIR / "fulltext_manifest.json").read_text())["documents"]
    for name, meta in documents.items():
        source = _DATA_DIR / "fulltext" / name
        if not source.exists():
            continue
        is_pdf = meta["content_type"] == "application/pdf"
        body = _cut_to_text_pages(source) if is_pdf else source.read_bytes()
        (root / "fulltext" / name).write_bytes(body)
    return root


def light_corpus_fetcher() -> FixtureFetcher:
    """A fixture fetcher over the light corpus.

    Returns:
        A ``FixtureFetcher`` rooted at ``light_corpus_dir()``.
    """
    return FixtureFetcher(root=light_corpus_dir())


def light_document(name: str) -> bytes:
    """One document of the light corpus, by its file name in ``fulltext/``.

    Returns:
        The document's bytes (a long PDF cut to two text pages).
    """
    return (light_corpus_dir() / "fulltext" / name).read_bytes()
