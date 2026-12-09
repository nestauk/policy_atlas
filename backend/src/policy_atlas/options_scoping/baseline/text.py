"""What later scoping steps read of the baseline: its short form, or the whole of it.

Built by code only, from what the baseline walk stored. The short form
(:func:`baseline_short_form`) is the key findings, the summary of every other
section, the drivers and the measures that are not removed; the suggest,
longlist, option profile, constrain and shortlist steps read it. The whole
baseline (:func:`baseline_full_text`) is every section's full text with the
same drivers and measures; an option's assessment reads it without
citations, the report with them. No model call, and nothing is cut at a
character count.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core.prompt_fields import sanitize_prompt_field, scrub_nul
from policy_atlas.core.schema import (
    baseline_driver,
    baseline_measure,
    block,
    runs,
    synthesis_result,
)
from policy_atlas.options_scoping.reads.write import cited_prose

#: The driver's size when no document gives one.
NO_SIZE_FOUND = "no size found"

# A document handle (``D`` and eight hex digits), with an optional line part
# such as `` L18-23`` or `` L18``.
_HANDLE = r"\bD[0-9A-F]{8}\b(?:\s+L\d+(?:\s*[-\u2013\u2014]\s*L?\d+)?)?"
# The spaces before a removed handle go with it, so no double space or space
# before a full stop or comma is left; the rest of the text is not touched.
_HANDLE_TOKENS = re.compile(
    rf"[ \t]*(?:\[\s*{_HANDLE}(?:\s*[,;]\s*{_HANDLE})*\s*\]|{_HANDLE})"
)


@dataclass(frozen=True)
class StoredBaseline:
    """The task's latest baseline and the walk that wrote it.

    Attributes:
        walk_id: The baseline walk (``capability_run_id``); its measures,
            drivers and powers carry this id.
        blocks: ``synthesis_result.blocks``: the section list.
    """

    walk_id: uuid.UUID
    blocks: list[Mapping[str, Any]]


def stored_baseline(conn: Connection, task_id: uuid.UUID) -> StoredBaseline | None:
    """Find the task's latest baseline, as ``GET /tasks/{id}/artefact`` does.

    Args:
        conn: Open connection.
        task_id: The scoping task.

    Returns:
        The baseline, or ``None`` when the task has none.
    """
    row = conn.execute(
        select(synthesis_result.c.blocks, runs.c.capability_run_id)
        .join(runs, runs.c.run_id == synthesis_result.c.run_id)
        .where(synthesis_result.c.task_id == task_id)
        .order_by(
            synthesis_result.c.created_at.desc(),
            synthesis_result.c.synthesis_result_id.desc(),
        )
        .limit(1)
    ).one_or_none()
    if row is None or row.capability_run_id is None:
        return None
    specs = row.blocks if isinstance(row.blocks, list) else []
    return StoredBaseline(
        walk_id=uuid.UUID(str(row.capability_run_id)),
        blocks=[spec for spec in specs if isinstance(spec, Mapping)],
    )


def clean_text(value: str | None) -> str:
    """Strip control characters from stored text for a prompt; never cut.

    Args:
        value: Stored text, or ``None``.

    Returns:
        The text with ``sanitize_prompt_field``'s stripping and no cap.
    """
    text = value or ""
    return sanitize_prompt_field(text, max_chars=len(text))


def fence(tag: str, attributes: Mapping[str, str], body: str) -> str:
    """One fenced block of data; ``</`` in the data cannot close its own fence.

    Args:
        tag: The block's tag, such as ``section``.
        attributes: Its attributes; each value is cleaned and its double
            quotes become single quotes.
        body: The data inside.

    Returns:
        ``<tag a="…">``, the body, then ``</tag>``, one per line.
    """
    attrs = " ".join(
        f'{key}="{clean_text(value).replace(chr(34), chr(39))}"'
        for key, value in attributes.items()
    )
    return f"<{tag} {attrs}>\n{body.replace('</', '<\\/')}\n</{tag}>"


def _section(title: str, body: str) -> str:
    return fence("section", {"title": title}, body)


def _sections(conn: Connection, specs: list[Mapping[str, Any]]) -> list[str]:
    """The key findings in full, then each other section's heading and summary."""
    ids = [
        uuid.UUID(spec["block_id"]) for spec in specs if isinstance(spec.get("block_id"), str)
    ]
    stored = {
        str(row.block_id): row
        for row in conn.execute(
            select(block.c.block_id, block.c.content, block.c.summary).where(
                block.c.block_id.in_(ids)
            )
        )
    } if ids else {}
    out: list[str] = []
    for spec in specs:
        row = stored.get(str(spec.get("block_id")))
        title = str(spec.get("title") or "")
        if row is None:
            continue
        if spec.get("role") == "key_findings":
            out.append(_section(title, clean_text(row.content).strip()))
        else:
            summary = clean_text(row.summary).strip() or "No summary was checked."
            out.append(_section(title, summary))
    return out


def without_handles(text: str) -> str:
    """Remove every document handle from a text, for a writer that may cite only its own documents.

    A bracketed citation (one handle or several, each with an optional line
    part) goes whole, as does a bare handle, each with the spaces before it, so
    no double space or space before a full stop or comma is left.

    Args:
        text: The text.

    Returns:
        The text with no handle.
    """
    return _HANDLE_TOKENS.sub("", text)


def _without_handles_in(value: Any) -> Any:
    """:func:`without_handles` on every text inside stored JSON."""
    if isinstance(value, str):
        return without_handles(value)
    if isinstance(value, list):
        return [_without_handles_in(item) for item in value]
    if isinstance(value, dict):
        return {key: _without_handles_in(item) for key, item in value.items()}
    return value


def measure_changed_by_user(row: Any) -> bool:
    """Whether the user added or changed a stored measure.

    Args:
        row: A ``baseline_measure`` row.

    Returns:
        ``True`` for a measure the user added, changed or removed.
    """
    return bool(row.origin == "user" or row.changed_from is not None)


def _ledger_blocks(
    conn: Connection, task_id: uuid.UUID, walk_id: uuid.UUID, *, cited: bool = True
) -> list[str]:
    """The drivers and the measures that are not removed, as two fenced blocks.

    With ``cited=False`` no document handle is left in any of their text.
    """

    def text(value: str | None) -> str:
        return clean_text(value) if cited else without_handles(clean_text(value))

    # The ledger's stored order (``ledger.load_ledger``, which this module
    # cannot import: the ledger step imports the readers' plan helper).
    measures = conn.execute(
        select(baseline_measure)
        .where(baseline_measure.c.task_id == task_id)
        .where(baseline_measure.c.capability_run_id == walk_id)
        .where(baseline_measure.c.removed.is_(False))
        .order_by(baseline_measure.c.created_at, baseline_measure.c.baseline_measure_id)
    ).all()
    names = {str(row.baseline_measure_id): row.name for row in measures}
    drivers = conn.execute(
        select(baseline_driver)
        .where(baseline_driver.c.task_id == task_id)
        .where(baseline_driver.c.capability_run_id == walk_id)
        .order_by(baseline_driver.c.position)
    ).all()
    drivers_json = json.dumps(
        [
            {
                "name": text(driver.name),
                "evidence": text(driver.evidence),
                "size": text(driver.size) if driver.size else NO_SIZE_FOUND,
                "measures_acting_on_it": [
                    text(names[str(m)]) for m in driver.measures if str(m) in names
                ],
            }
            for driver in drivers
        ],
        ensure_ascii=False,
        indent=1,
    )
    measures_json = json.dumps(
        [
            {
                "name": text(row.name),
                "what_it_does": text(row.what_it_does),
                "responsible_body": text(row.responsible_body),
                "applies_in": text(row.applies_in),
                "state": row.state,
                "events": row.events if cited else _without_handles_in(row.events),
                "changed_by_user": measure_changed_by_user(row),
            }
            for row in measures
        ],
        ensure_ascii=False,
        indent=1,
    )
    return [_section("Drivers", drivers_json), _section("Measures", measures_json)]


def baseline_full_text(conn: Connection, task_id: uuid.UUID, *, cited: bool = True) -> str:
    """Build the whole stored baseline for a prompt, with nothing cut.

    Every section's full text as stored, in order; then the drivers and the
    measures that are not removed, as in the short form. Each part is one
    fenced block of data.

    Args:
        conn: Open connection.
        task_id: The scoping task.
        cited: Follow each checked sentence with its citations
            (:func:`~policy_atlas.options_scoping.reads.write.cited_prose`),
            for the report; ``False`` gives the stored text with no citation
            and no document handle anywhere (:func:`without_handles`), for a
            writer that may cite only its own documents.

    Returns:
        The baseline, or a plain line when the task has none.
    """
    baseline = stored_baseline(conn, task_id)
    if baseline is None:
        return "No baseline sections."
    ids = {
        str(spec["block_id"]): uuid.UUID(spec["block_id"])
        for spec in baseline.blocks
        if isinstance(spec.get("block_id"), str)
    }
    if cited:
        texts = cited_prose(conn, ids.values())
    else:
        texts = {
            row.block_id: without_handles(scrub_nul(row.content or ""))
            for row in conn.execute(
                select(block.c.block_id, block.c.content).where(
                    block.c.block_id.in_(list(ids.values()))
                )
            )
        }
    sections = [
        _section(str(spec.get("title") or ""), clean_text(texts[ids[key]]).strip())
        for spec in baseline.blocks
        if (key := str(spec.get("block_id"))) in ids and ids[key] in texts
    ]
    return "\n\n".join(
        [*sections, *_ledger_blocks(conn, task_id, baseline.walk_id, cited=cited)]
    )


def baseline_short_form(conn: Connection, task_id: uuid.UUID) -> str:
    """Build the baseline's short form for a later scoping step's prompt.

    The key findings in full; every other section as its heading and its
    checked summary; the drivers (name, evidence, size or "no size found",
    the measures that act on it); the measures that are not removed (name,
    what it does, responsible body, where it applies, state, dated events,
    and whether the user changed it). Each part is one fenced block of data.

    Args:
        conn: Open connection.
        task_id: The scoping task.

    Returns:
        The short form, or a plain line when the task has no baseline.
    """
    baseline = stored_baseline(conn, task_id)
    if baseline is None:
        return "No baseline sections."
    blocks = [
        *_sections(conn, baseline.blocks),
        *_ledger_blocks(conn, task_id, baseline.walk_id),
    ]
    return "\n\n".join(blocks)
