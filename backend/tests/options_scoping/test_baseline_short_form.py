"""The baseline's short form: made by code from the stored baseline, never cut."""

from __future__ import annotations

import json
import re

from sqlalchemy.engine import Connection

from policy_atlas.options_scoping.baseline.short_form import baseline_short_form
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
