"""Cost-benefit model engine: hand-computed numbers, the formula grammar, and golden parity."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

import policy_atlas.labs.vfm.engine as engine

SETTINGS = {
    "appraisal_years": 3,
    "health_uprating": {"rate": 0.02},
    "discount": {"schedule": [{"from_year": 0, "to_year": 30, "rate": 0.03}]},
}


def _param(pid: str, value: float, kind: str = "scale") -> dict[str, Any]:
    return {
        "id": pid,
        "label": pid,
        "value": value,
        "low": value / 2,
        "high": value * 2,
        "unit": "",
        "kind": kind,
        "evidence": "assumed",
        "source": None,
        "assumption": "test",
        "toc": None,
    }


def _tiny(health: bool = False) -> dict[str, Any]:
    """Two steps: 100 children x £10 a year for 3 years, against £500 up front."""
    return {
        "id": "tiny",
        "title": "Tiny",
        "toc": {"boxes": [], "links": []},
        "channel": {"id": "pool", "base": 1000},
        "parameters": [_param("n", 100), _param("v", 10), _param("c", 500, "cost")],
        "steps": [
            {"id": "benefit", "label": "b", "formula": "n * v", "unit": "£", "toc": None},
            {"id": "cost", "label": "c", "formula": "c", "unit": "£", "toc": None},
        ],
        "streams": [
            {
                "step": "benefit",
                "type": "benefit",
                "who": "individuals",
                "profile": "annual",
                "start_year": 0,
                "end_year": 99,
                "health": health,
            },
            {
                "step": "cost",
                "type": "cost",
                "who": "public",
                "profile": "one_off",
                "start_year": 0,
                "end_year": 0,
                "health": False,
            },
        ],
        "headline": "benefit",
        "settings": SETTINGS,
    }


def test_hand_computed_npsv_and_bcr() -> None:
    m = _tiny()
    a = engine.appraise(m, engine.evaluate(m))
    pvb = 1000 + 1000 / 1.03 + 1000 / 1.03**2
    assert a["pv_benefits"] == pytest.approx(pvb, abs=1e-9)
    assert a["npsv"] == pytest.approx(pvb - 500, abs=1e-9)
    assert a["bcr"] == pytest.approx(pvb / 500, abs=1e-12)
    assert engine.check(m) == []


def test_health_benefits_are_uprated() -> None:
    m = _tiny(health=True)
    a = engine.appraise(m, engine.evaluate(m))
    pvb = 1000 + 1000 * 1.02 / 1.03 + 1000 * 1.02**2 / 1.03**2
    assert a["pv_benefits"] == pytest.approx(pvb, abs=1e-9)


@pytest.mark.parametrize(
    "bad",
    [
        "__import__('os')",
        "n.real",
        "(1).__class__",
        "[n]",
        "n if v else c",
        "open('x')",
        "min(n)",
        "n // v",
    ],
)
def test_formula_grammar_rejects_code(bad: str) -> None:
    with pytest.raises(engine.FormulaError):
        engine.calc(bad, {"n": 1.0, "v": 2.0, "c": 3.0})


def test_random_draws_match_the_browser_generator() -> None:
    # The first draw from this seed under the JavaScript copy of the engine.
    assert engine.mulberry32(20261219)() == 0.7163112792186439
    assert engine.simulate(_tiny(), 50, 7) == engine.simulate(_tiny(), 50, 7)


def test_package_overlap_never_exceeds_the_pool() -> None:
    big = _tiny()
    big["parameters"][0]["value"] = 90  # 900 of a 1000 pool each
    other = copy.deepcopy(big)
    other["id"] = "other"
    v = engine.evaluate(engine.package([big, other]))
    assert v["pool__combined"] == pytest.approx(1000 * (1 - 0.1 * 0.1))


def test_examples_reproduce_the_golden_numbers() -> None:
    golden = json.loads((Path(__file__).parent / "vfm_golden.json").read_text())
    models = [engine.load_model(p) for p in sorted((engine.HERE / "models").glob("*.json"))]
    assert models == golden["models"]
    for model in [*models, engine.package(models)]:
        got = json.loads(json.dumps(engine.report(model, golden["draws"], golden["seed"])))
        assert got == golden["results"][model["id"]], model["id"]
