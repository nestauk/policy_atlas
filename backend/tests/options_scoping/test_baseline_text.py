"""The baseline's short form: made by code from the stored baseline, never cut."""

from __future__ import annotations

import json
import re

from sqlalchemy.engine import Connection

from policy_atlas.options_scoping.baseline.text import baseline_full_text, baseline_short_form
from tests.options_scoping.test_longlist import _Walk


def _block(short_form: str, title: str) -> str:
    match = re.search(rf'<section title="{title}">\n(.*?)\n</section>', short_form, re.S)
    assert match is not None, title
    return match.group(1)


def test_the_short_form_holds_key_findings_summaries_drivers_and_measures(
    conn: Connection,
) -> None:
    walk = _Walk(conn)
    walk.baseline(
        key_findings="One in eight young people are out of work.",
        sections=[
            ("The problem now", "A long account of the problem. " * 2_000, "It is getting worse."),
            ("What is not known", "Little is known about rural areas.", None),
        ],
        measures=[
            {"name": "Youth guarantee", "events": [{"date": "2024-04", "marks": "started"}]},
            {"name": "Old scheme", "removed": True},
            {"name": "Kickstart", "origin": "user"},
        ],
        drivers=[
            {"name": "Few entry-level jobs", "size": "40% of the gap", "measures": [0, 1]},
            {"name": "Poor transport", "size": None},
        ],
    )

    short = baseline_short_form(conn, walk.task_id)

    assert _block(short, "Key findings") == "One in eight young people are out of work."
    assert _block(short, "The problem now") == "It is getting worse."
    assert "A long account of the problem." not in short
    assert _block(short, "What is not known") == "No summary was checked."
    drivers = json.loads(_block(short, "Drivers"))
    assert drivers == [
        {
            "name": "Few entry-level jobs",
            "evidence": "Some evidence.",
            "size": "40% of the gap",
            "measures_acting_on_it": ["Youth guarantee"],
        },
        {
            "name": "Poor transport",
            "evidence": "Some evidence.",
            "size": "no size found",
            "measures_acting_on_it": [],
        },
    ]
    measures = json.loads(_block(short, "Measures"))
    assert [m["name"] for m in measures] == ["Youth guarantee", "Kickstart"]
    assert measures[0] == {
        "name": "Youth guarantee",
        "what_it_does": "It does something.",
        "responsible_body": "The government",
        "applies_in": "England",
        "state": "in_force",
        "events": [{"date": "2024-04", "marks": "started"}],
        "changed_by_user": False,
    }
    assert measures[1]["changed_by_user"] is True


def test_a_task_with_no_baseline_reads_a_plain_line(conn: Connection) -> None:
    walk = _Walk(conn)
    assert baseline_short_form(conn, walk.task_id) == "No baseline sections."


_HANDLE = re.compile(r"D[0-9A-F]{8}", re.IGNORECASE)


def _baseline_with_handles(walk: _Walk) -> None:
    walk.baseline(
        key_findings="Fares rose [df4dc9c94 l18-23].",  # a handle in lower case
        sections=[("The problem now", "It grew [DF4DC9C94 L1; D0A1B2C3D L4-9], then fell.", None)],
        measures=[
            {
                "name": "Youth guarantee",
                "what_it_does": "Pays wages (D0A1B2C3D L2).",
                "events": [{"date": "2024-04", "marks": "started per DF4DC9C94"}],
            }
        ],
        drivers=[
            {
                "name": "Few jobs",
                "evidence": "Vacancies fell by a third [DF4DC9C94 L18-23].",
                "size": "40% D0A1B2C3D L7, the largest",
            }
        ],
    )


def test_the_baseline_for_a_writer_citing_only_its_own_documents_holds_no_handle(
    conn: Connection,
) -> None:
    walk = _Walk(conn)
    _baseline_with_handles(walk)

    plain = baseline_full_text(conn, walk.task_id, cited=False)

    assert _HANDLE.search(plain) is None
    assert _block(plain, "Key findings") == "Fares rose."
    assert _block(plain, "The problem now") == "It grew, then fell."
    (driver,) = json.loads(_block(plain, "Drivers"))
    assert driver["evidence"] == "Vacancies fell by a third."
    assert driver["size"] == "40%, the largest"
    (measure,) = json.loads(_block(plain, "Measures"))
    assert measure["what_it_does"] == "Pays wages ()."
    assert measure["events"] == [{"date": "2024-04", "marks": "started per"}]


def test_the_cited_baseline_keeps_every_handle_as_stored(conn: Connection) -> None:
    walk = _Walk(conn)
    _baseline_with_handles(walk)

    cited = baseline_full_text(conn, walk.task_id)

    (driver,) = json.loads(_block(cited, "Drivers"))
    assert driver["evidence"] == "Vacancies fell by a third [DF4DC9C94 L18-23]."
    assert driver["size"] == "40% D0A1B2C3D L7, the largest"
    (measure,) = json.loads(_block(cited, "Measures"))
    assert measure["what_it_does"] == "Pays wages (D0A1B2C3D L2)."
    assert measure["events"] == [{"date": "2024-04", "marks": "started per DF4DC9C94"}]
