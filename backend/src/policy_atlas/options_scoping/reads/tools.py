"""The analysts' tools over the documents a walk holds.

:class:`DocumentTools` binds the tools to one task, the set of documents the
caller holds, what the reads are for and the walk. Each tool is a plain
callable that returns a JSON-ready dict for the model; a bad argument (an
unknown document, a range outside the text) comes back as ``{"error": ...}``,
so the model can correct itself. Every query filters on the task and on the
held set, so no tool can reach a document of another task, whatever handle
the model sends.

- :meth:`DocumentTools.catalogue`: every held document's handle, year,
  publisher kind, text kind, title and card.
- :meth:`DocumentTools.document_notes`: a document's first read (card, notes,
  outline); with no first read, its abstract.
- :meth:`DocumentTools.search_text`: a word or phrase search over the held
  texts, in SQL, answered as handle and line with the lines around each hit.
- :meth:`DocumentTools.read_lines`: a range of lines; each call stores one
  ``document_read`` row.

For chat, every result that returns numbered lines also names the chunk each
run of lines lies in (``chunks``), because chat cites chunk ids.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import and_, select
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.schema import (
    chunk,
    document_read,
    source_snapshot,
    task_source_snapshot,
)
from policy_atlas.options_scoping.reads.handles import document_handle, resolve_handle
from policy_atlas.options_scoping.reads.limits import (
    READ_LINES_MAX,
    SEARCH_CONTEXT_LINES,
    SEARCH_DOCUMENT_LIMIT,
    SEARCH_HIT_LIMIT,
    SEARCH_MAX_WORDS,
    SEARCH_MIN_LETTERS,
)
from policy_atlas.options_scoping.reads.lines import (
    LINE_POLICY,
    DocumentText,
    Line,
    load_documents,
    render_lines,
)

ToolPurpose = Literal["analyst", "chat"]

_UNKNOWN = "No held document has that id. Use catalogue() for the ids."


def _chunk_groups(lines: Sequence[Line]) -> list[dict[str, Any]]:
    """Name the chunk of each run of lines: ``{"chunk_id", "line_from", "line_to"}``.

    Heading lines lie in no chunk and are left out.
    """
    groups: list[dict[str, Any]] = []
    for line in lines:
        if line.chunk_id is None:
            continue
        if groups and groups[-1]["chunk_id"] == str(line.chunk_id) and (
            groups[-1]["line_to"] == line.number - 1
        ):
            groups[-1]["line_to"] = line.number
        else:
            groups.append(
                {"chunk_id": str(line.chunk_id), "line_from": line.number, "line_to": line.number}
            )
    return groups


def _like_escape(word: str) -> str:
    return word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass(frozen=True)
class DocumentTools:
    """The four read tools, bound to one task and the documents a caller holds.

    Attributes:
        db: A connection (reads and writes join its transaction), or an engine
            or a factory of short transactions (each ``read_lines`` row commits
            on its own, for a tool loop that runs outside the step's
            transaction).
        task_id: The task.
        held: The task's document rows the caller may read.
        purpose: ``"analyst"`` or ``"chat"``, stored on each line read.
        step: The model step that reads, stored on each line read.
        prompt_version: That step's prompt version, stored on each line read.
        capability_run_id: The walk, stored on each line read; ``None`` for chat.
    """

    db: Connection | Engine | ConnectFactory
    task_id: uuid.UUID
    held: frozenset[uuid.UUID]
    purpose: ToolPurpose
    step: str
    prompt_version: str
    capability_run_id: uuid.UUID | None = None

    @contextmanager
    def _conn(self) -> Iterator[Connection]:
        if isinstance(self.db, Connection):
            context: AbstractContextManager[Connection] = nullcontext(self.db)
        elif isinstance(self.db, Engine):
            context = self.db.begin()
        else:
            context = self.db()
        with context as conn:
            yield conn

    def _held_rows(self) -> Any:
        tss = task_source_snapshot
        return and_(
            tss.c.task_id == self.task_id,
            tss.c.task_source_snapshot_id.in_(list(self.held)),
        )

    def _numbered(self, lines: Sequence[Line]) -> dict[str, Any]:
        """Return ``lines`` rendered, plus their chunks when the reader is chat."""
        shown: dict[str, Any] = {"lines": render_lines(lines)}
        if self.purpose == "chat":
            shown["chunks"] = _chunk_groups(lines)
        return shown

    def _resolve(self, conn: Connection, document: str) -> uuid.UUID | None:
        if not self.held:
            return None
        return resolve_handle(conn, task_id=self.task_id, handle=str(document), held=self.held)

    def as_mapping(self) -> dict[str, Callable[..., dict[str, Any]]]:
        """Return the tools by the names the analyst prompt gives them.

        Returns:
            ``catalogue``, ``document_notes``, ``search_text`` and ``read_lines``.
        """
        return {
            "catalogue": self.catalogue,
            "document_notes": self.document_notes,
            "search_text": self.search_text,
            "read_lines": self.read_lines,
        }

    def catalogue(self) -> dict[str, Any]:
        """List every held document.

        Returns:
            ``{"documents": [...]}``, each with ``document`` (the handle),
            ``year``, ``publisher_kind`` (from its first read, else ``None``),
            ``text`` (``"full text"`` or ``"abstract only"``), ``title`` and
            ``card`` (``None`` before a first read), in handle order.
        """
        if not self.held:
            return {"documents": []}
        tss = task_source_snapshot
        with self._conn() as conn:
            rows = conn.execute(
                select(
                    tss.c.task_source_snapshot_id,
                    tss.c.full_text_snapshot_id,
                    tss.c.card,
                    source_snapshot.c.text_basis,
                    source_snapshot.c.metadata,
                )
                .join(
                    source_snapshot,
                    source_snapshot.c.source_snapshot_id == tss.c.source_snapshot_id,
                )
                .where(self._held_rows())
            ).all()
            kinds = self._publisher_kinds(conn)
        documents = [
            {
                "document": document_handle(row.task_source_snapshot_id),
                "year": (row.metadata or {}).get("year"),
                "publisher_kind": kinds.get(row.task_source_snapshot_id),
                "text": (
                    "full text"
                    if row.full_text_snapshot_id is not None or row.text_basis == "full_text"
                    else "abstract only"
                ),
                "title": (row.metadata or {}).get("title"),
                "card": row.card,
            }
            for row in rows
        ]
        return {"documents": sorted(documents, key=lambda d: d["document"])}

    def _first_reads(
        self, conn: Connection, ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        rows = conn.execute(
            select(document_read.c.task_source_snapshot_id, document_read.c.content)
            .where(document_read.c.task_id == self.task_id)
            .where(document_read.c.purpose == "first_read")
            .where(document_read.c.task_source_snapshot_id.in_(ids))
            .order_by(document_read.c.created_at)
        ).all()
        return {row.task_source_snapshot_id: dict(row.content or {}) for row in rows}

    def _publisher_kinds(self, conn: Connection) -> dict[uuid.UUID, Any]:
        rows = conn.execute(
            select(
                document_read.c.task_source_snapshot_id,
                document_read.c.content["publisher_kind"].astext,
            )
            .where(document_read.c.task_id == self.task_id)
            .where(document_read.c.purpose == "first_read")
            .where(document_read.c.task_source_snapshot_id.in_(list(self.held)))
        ).all()
        return {tss_id: kind for tss_id, kind in rows}

    def document_notes(self, document: str) -> dict[str, Any]:
        """Return one document's first read, or its abstract when it has none.

        Args:
            document: The document's handle.

        Returns:
            With a first read: ``document``, ``text`` (what the read was made
            from), ``card`` (for chat only: an analyst has it from the
            catalogue), ``notes`` (each with quote and lines) and ``outline``.
            Without one: ``document``, ``text`` and ``abstract``: the numbered
            lines when only the abstract is held (so the numbers match
            :meth:`read_lines`; for chat with ``chunks``), else the abstract
            unnumbered with ``lines`` (the full text's line count) to read.
            ``{"error": ...}`` for an unknown document.
        """
        with self._conn() as conn:
            tss_id = self._resolve(conn, document)
            if tss_id is None:
                return {"error": _UNKNOWN}
            handle = document_handle(tss_id)
            read = self._first_reads(conn, [tss_id]).get(tss_id)
            if read is not None:
                # An analyst already has the card from the catalogue.
                card = {} if self.purpose == "analyst" else {"card": read.get("card")}
                return {
                    "document": handle,
                    "text": read.get("text_kind"),
                    **card,
                    "notes": read.get("notes", []),
                    "outline": read.get("outline", []),
                }
            text = load_documents(conn, task_id=self.task_id, task_source_snapshot_ids=[tss_id])[
                tss_id
            ]
            if text.text_kind == "abstract only":
                numbered = self._numbered(text.lines)
                return {"document": handle, "text": text.text_kind,
                        "abstract": numbered.pop("lines"), **numbered}
            metadata = conn.execute(
                select(source_snapshot.c.metadata)
                .join(
                    task_source_snapshot,
                    task_source_snapshot.c.source_snapshot_id
                    == source_snapshot.c.source_snapshot_id,
                )
                .where(task_source_snapshot.c.task_source_snapshot_id == tss_id)
                .where(task_source_snapshot.c.task_id == self.task_id)
            ).scalar_one()
        return {
            "document": handle,
            "text": text.text_kind,
            "abstract": (metadata or {}).get("abstract"),
            "lines": len(text.lines),
        }

    def search_text(self, words: str) -> dict[str, Any]:
        """Search the held texts for a word or phrase.

        Case is ignored and any run of spaces or line breaks matches a space.
        A phrase split by a heading line is not found.

        Args:
            words: The word or phrase.

        Returns:
            ``words``, ``hits`` (each ``document``, ``line`` and ``lines``: the
            hit with :data:`SEARCH_CONTEXT_LINES` lines each side, numbered; for
            chat also ``chunks``; for an analyst, hits whose windows overlap or
            touch are one window, with the later hit lines as ``also_at``),
            ``total`` and, when more than :data:`SEARCH_HIT_LIMIT` were found,
            ``note`` saying the list was cut.
        """
        tokens = str(words).split()
        if not tokens:
            return {"error": "Give a word or phrase to search for."}
        # A one-letter search matches every document and would load them all.
        if sum(len(token) for token in tokens) < SEARCH_MIN_LETTERS:
            return {"error": f"Give at least {SEARCH_MIN_LETTERS} letters to search for."}
        if len(tokens) > SEARCH_MAX_WORDS:
            return {"error": f"Search for at most {SEARCH_MAX_WORDS} words at a time."}
        if not self.held:
            return {"words": words, "hits": [], "total": 0}
        tss = task_source_snapshot
        snapshot = (tss.c.full_text_snapshot_id == chunk.c.source_snapshot_id) | (
            tss.c.full_text_snapshot_id.is_(None)
            & (tss.c.source_snapshot_id == chunk.c.source_snapshot_id)
        )
        query = (
            select(tss.c.task_source_snapshot_id)
            .distinct()
            .join(chunk, snapshot)
            .where(self._held_rows())
        )
        for token in tokens:
            query = query.where(chunk.c.content.ilike(f"%{_like_escape(token)}%", escape="\\"))
        pattern = re.compile(r"\s+".join(re.escape(t) for t in tokens), re.IGNORECASE)
        with self._conn() as conn:
            ids = list(conn.execute(query.limit(SEARCH_DOCUMENT_LIMIT + 1)).scalars())
            too_many = len(ids) > SEARCH_DOCUMENT_LIMIT
            ids = ids[:SEARCH_DOCUMENT_LIMIT]
            documents = load_documents(conn, task_id=self.task_id, task_source_snapshot_ids=ids)
        found = [
            (tss_id, line_number)
            for tss_id in sorted(documents, key=document_handle)
            for line_number in sorted(_hit_lines(documents[tss_id], pattern))
        ]
        # Each window: document, the hit lines in it, its first and last line.
        windows: list[tuple[uuid.UUID, list[int], int, int]] = []
        for tss_id, line_number in found[:SEARCH_HIT_LIMIT]:
            lo = max(1, line_number - SEARCH_CONTEXT_LINES)
            hi = min(len(documents[tss_id].lines), line_number + SEARCH_CONTEXT_LINES)
            last = windows[-1] if windows else None
            # For an analyst, windows that overlap or touch are one, so no line repeats.
            if self.purpose == "analyst" and last and last[0] == tss_id and lo <= last[3] + 1:
                windows[-1] = (tss_id, [*last[1], line_number], last[2], hi)
            else:
                windows.append((tss_id, [line_number], lo, hi))
        hits = [
            {
                "document": document_handle(tss_id),
                "line": at[0],
                **({"also_at": at[1:]} if len(at) > 1 else {}),
                **self._numbered(documents[tss_id].lines[lo - 1 : hi]),
            }
            for tss_id, at, lo, hi in windows
        ]
        result: dict[str, Any] = {"words": words, "hits": hits, "total": len(found)}
        if too_many:
            result["note"] = (
                f"More than {SEARCH_DOCUMENT_LIMIT} documents contain these words; "
                "only some were searched. Search for more particular words."
            )
        elif len(found) > SEARCH_HIT_LIMIT:
            result["note"] = (
                f"Showing the first {SEARCH_HIT_LIMIT} of {len(found)} hits. "
                "Search for more particular words to see the others."
            )
        return result

    def read_lines(self, document: str, line_from: int, line_to: int) -> dict[str, Any]:
        """Read a range of a held document's lines and store the read.

        A range longer than :data:`READ_LINES_MAX` is cut, and the result says so.

        Args:
            document: The document's handle.
            line_from: The first line, from 1.
            line_to: The last line, inclusive.

        Returns:
            ``document``, ``line_from``, ``line_to`` (as read), ``lines`` (the
            numbered text), for chat ``chunks``, and, when cut, ``note``;
            ``{"error": ...}`` for an
            unknown document or a range outside the text.
        """
        with self._conn() as conn:
            tss_id = self._resolve(conn, document)
            if tss_id is None:
                return {"error": _UNKNOWN}
            text: DocumentText = load_documents(
                conn, task_id=self.task_id, task_source_snapshot_ids=[tss_id]
            )[tss_id]
            total = len(text.lines)
            try:
                first, last = int(line_from), int(line_to)
            except (TypeError, ValueError):
                return {"error": "line_from and line_to must be whole numbers."}
            if not 1 <= first <= last <= total:
                return {"error": f"The document has lines 1 to {total}; ask for a range inside it."}
            read_to = min(last, first + READ_LINES_MAX - 1)
            conn.execute(
                document_read.insert().values(
                    document_read_id=uuid.uuid4(),
                    task_id=self.task_id,
                    task_source_snapshot_id=tss_id,
                    purpose=self.purpose,
                    step=self.step,
                    prompt_version=self.prompt_version,
                    line_policy=LINE_POLICY,
                    line_from=first,
                    line_to=read_to,
                    content=None,
                    capability_run_id=self.capability_run_id,
                    created_at=datetime.now(UTC),
                )
            )
        result: dict[str, Any] = {
            "document": document_handle(tss_id),
            "line_from": first,
            "line_to": read_to,
            **self._numbered(text.lines[first - 1 : read_to]),
        }
        if read_to < last:
            result["note"] = (
                f"Cut at {READ_LINES_MAX} lines; read from line {read_to + 1} for the rest."
            )
        return result


def _hit_lines(text: DocumentText, pattern: re.Pattern[str]) -> Iterator[int]:
    """Yield the number of the line each match starts on, once per line."""
    seen: set[int] = set()
    by_chunk: dict[uuid.UUID, list[Line]] = {}
    for line in text.lines:
        if line.chunk_id is not None:
            by_chunk.setdefault(line.chunk_id, []).append(line)
    for chunk_id, lines in by_chunk.items():
        for match in pattern.finditer(text.contents[chunk_id]):
            at = match.start()
            hit = next((ln for ln in lines if at < ln.end), None)
            if hit is not None and hit.number not in seen:
                seen.add(hit.number)
                yield hit.number
