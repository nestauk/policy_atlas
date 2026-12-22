import copy
import unittest

import engine

SETTINGS = {"appraisal_years": 3, "health_uprating": {"rate": 0.02},
            "discount": {"schedule": [{"from_year": 0, "to_year": 30, "rate": 0.03}]}}


def param(id, value, kind="scale"):
    return {"id": id, "label": id, "value": value, "low": value / 2, "high": value * 2,
            "unit": "", "kind": kind, "evidence": "assumed", "source": None,
            "assumption": "test", "toc": None}


def tiny(health=False):
    """Two steps: 100 children x £10 a year for 3 years, against £500 up front."""
    return {
        "id": "tiny", "title": "Tiny", "toc": {"boxes": [], "links": []},
        "channel": {"id": "pool", "base": 1000},
        "parameters": [param("n", 100), param("v", 10), param("c", 500, "cost")],
        "steps": [{"id": "benefit", "label": "b", "formula": "n * v", "unit": "£", "toc": None},
                  {"id": "cost", "label": "c", "formula": "c", "unit": "£", "toc": None}],
        "streams": [{"step": "benefit", "type": "benefit", "who": "individuals",
                     "profile": "annual", "start_year": 0, "end_year": 99, "health": health},
                    {"step": "cost", "type": "cost", "who": "public",
                     "profile": "one_off", "start_year": 0, "end_year": 0, "health": False}],
        "headline": "benefit", "settings": SETTINGS,
    }


class EngineTest(unittest.TestCase):
    def test_hand_computed_npsv_and_bcr(self):
        m = tiny()
        a = engine.appraise(m, engine.evaluate(m))
        pvb = 1000 + 1000 / 1.03 + 1000 / 1.03 ** 2
        self.assertAlmostEqual(a["pv_benefits"], pvb, places=9)
        self.assertAlmostEqual(a["npsv"], pvb - 500, places=9)
        self.assertAlmostEqual(a["bcr"], pvb / 500, places=12)
        self.assertEqual(engine.check(m), [])

    def test_health_benefits_are_uprated(self):
        m = tiny(health=True)
        a = engine.appraise(m, engine.evaluate(m))
        pvb = 1000 + 1000 * 1.02 / 1.03 + 1000 * 1.02 ** 2 / 1.03 ** 2
        self.assertAlmostEqual(a["pv_benefits"], pvb, places=9)

    def test_grammar_rejects_code(self):
        for bad in ["__import__('os')", "n.real", "(1).__class__", "[n]", "n if v else c",
                    "open('x')", "min(n)", "n // v"]:
            with self.assertRaises(engine.FormulaError, msg=bad):
                engine.calc(bad, {"n": 1.0, "v": 2.0, "c": 3.0})
        self.assertEqual(engine.calc("-2 ** 2 + clip(5, 0, 3) * max(1, 2)", {}), 2.0)

    def test_prng_is_reproducible_and_matches_js(self):
        a, b = engine.mulberry32(20261219), engine.mulberry32(20261219)
        self.assertEqual([a() for _ in range(5)], [b() for _ in range(5)])
        c = engine.mulberry32(20261219)
        # first draw from the same seed under node's engine.js
        self.assertEqual(c(), 0.7163112792186439)
        self.assertEqual(engine.simulate(tiny(), 50, 7), engine.simulate(tiny(), 50, 7))

    def test_package_overlap_never_exceeds_base(self):
        big = tiny()
        big["parameters"][0]["value"] = 90  # 900 of a 1000 pool each
        other = copy.deepcopy(big)
        other["id"] = "other"
        v = engine.evaluate(engine.package([big, other]))
        self.assertLessEqual(v["pool__combined"], 1000)
        self.assertAlmostEqual(v["pool__combined"], 1000 * (1 - 0.1 * 0.1))


if __name__ == "__main__":
    unittest.main()
