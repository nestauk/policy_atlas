"""Offline checks for the options scoping evals. No network, database or model calls.

Run: uv run --project backend python \
    scripts/evals/options_scoping/tests/test_options_scoping_evals.py
"""

import json

import _bootstrap  # noqa: F401
from options_eval import (
    MEASURES_KEY,
    ROOT,
    STATES,
    candidates,
    load_key,
    match_references,
    state_right,
    summarise,
)


def test_measures_key_loads_with_53_allowed_states() -> None:
    key = load_key()
    measures = key["measures"]
    assert len(measures) == 53
    assert len({m["id"] for m in measures}) == 53
    assert {m["state"] for m in measures} <= set(STATES)
    assert key["as_of"]
    assert all(m["reference_state"] and m["nation"] for m in measures)


def test_example_option_key_has_the_documented_shape() -> None:
    example = json.loads((ROOT / "reference/options/_example.json").read_text())
    assert example["_note"].startswith("EXAMPLE ONLY")
    assert {"title", "publisher", "year", "url", "licence_note"} <= set(
        example["source"]
    )
    assert all({"id", "point"} <= set(p) for p in example["key_points"])
    assert all({"title", "doi", "url"} <= set(r) for r in example["references"])


def test_state_comparison_is_exact() -> None:
    assert state_right("in_force", "in_force")
    assert not state_right("in_force", "announced")
    assert not state_right("not_clear", None)


def test_candidates_share_a_word_or_overlap() -> None:
    rows = [
        {"id": "L1", "name": "Soft drinks levy", "what_it_does": "taxes sugar"},
        {"id": "L2", "name": "Free school meals", "what_it_does": "lunch"},
        {"id": "L3", "name": "Ad rules", "what_it_does": "a levy on adverts"},
    ]
    shown = candidates({"name": "Soft Drinks Industry Levy"}, rows)
    assert [r["id"] for r in shown] == ["L1", "L3"]


def test_reference_matcher_by_doi_then_title() -> None:
    documents = [
        {"id": "d1", "title": "A Trial of Levies", "doi": "10.1/ABC"},
        {"id": "d2", "title": "Sugar, taxes  and Children!", "doi": None},
    ]
    references = [
        {"title": "anything", "doi": "https://doi.org/10.1/abc"},
        {"title": "Sugar taxes and children", "doi": None},
        {"title": "Sugar taxes and children", "doi": "10.9/other"},
        {"title": "Not held", "doi": None},
    ]
    assert match_references(references, documents) == ["d1", "d2", None, None]


def test_summary_arithmetic() -> None:
    results = [
        {"nation": "England", "match": "L1", "sure": "sure", "state_right": True},
        {"nation": "England", "match": "L2", "sure": "uncertain", "state_right": True},
        {"nation": "Wales", "match": "L3", "sure": "sure", "state_right": False},
        {"nation": "Wales", "match": None, "sure": "sure", "state_right": None},
    ]
    assert summarise(results) == {
        "total": 4,
        "held_sure": 2,
        "held_with_uncertain": 3,
        "right_state_sure": 1,
        "right_state_with_uncertain": 2,
        "missing_by_nation": {"England": "0 of 2", "Wales": "1 of 2"},
    }


def _main() -> None:
    assert MEASURES_KEY.is_file()
    test_measures_key_loads_with_53_allowed_states()
    test_example_option_key_has_the_documented_shape()
    test_state_comparison_is_exact()
    test_candidates_share_a_word_or_overlap()
    test_reference_matcher_by_doi_then_title()
    test_summary_arithmetic()
    print("ok")


if __name__ == "__main__":
    _main()
