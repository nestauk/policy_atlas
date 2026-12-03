"""The baseline scope's intent text, compiled from the plan."""

from __future__ import annotations

from policy_atlas.options_scoping.baseline.intent_prompt import compile_intent


def test_compile_intent_is_deterministic_and_carries_the_four_inputs() -> None:
    text = compile_intent(
        target_unit="young people aged 16 to 24 who are NEET",
        where="United Kingdom",
        intended_change="Reduce the number of 16 to 24 year olds who are NEET.",
        outcomes=["NEET rate", "sustained employment at 12 months"],
    )
    assert text == compile_intent(
        target_unit="young people aged 16 to 24 who are NEET",
        where="United Kingdom",
        intended_change="Reduce the number of 16 to 24 year olds who are NEET.",
        outcomes=["NEET rate", "sustained employment at 12 months"],
    )
    for piece in ("young people aged 16 to 24", "United Kingdom", "Reduce the number", "NEET rate"):
        assert piece in text
