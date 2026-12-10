#!/usr/bin/env python3
"""Write the load test's documents to a folder, to put in our own bucket.

Run it from ``backend/``: ``uv run python ../scripts/load/make_stub_documents.py DIR``.
Then copy them to the bucket the copy's stub mode reads (``STUB_DOCUMENTS``):
``aws s3 sync DIR s3://<bucket>/<prefix>/``. The documents are the ones
``policy_atlas.stubs.corpus`` makes in memory: web pages of 20,000 to 120,000
characters, each carrying a marker line that no real document has.
"""

# ruff: noqa: T201  (a script prints its report)
from __future__ import annotations

import sys
from pathlib import Path

from policy_atlas.stubs.corpus import DOCUMENT_COUNT, document_name, stub_document


def main(argv: list[str] | None = None) -> int:
    """Write every test document into the folder named on the command line."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        raise SystemExit("usage: make_stub_documents.py DIR")
    folder = Path(args[0])
    folder.mkdir(parents=True, exist_ok=True)
    for number in range(DOCUMENT_COUNT):
        (folder / document_name(number)).write_bytes(stub_document(number))
    print(f"{DOCUMENT_COUNT} documents in {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
