"""Write golden.json: every example model and their package, run through the Python engine.

The explorer re-runs the same models in JavaScript and checks it gets the same numbers.

Usage: ``python3 export.py``
"""

import json
from pathlib import Path

import engine

HERE = Path(__file__).parent


def main() -> None:
    models = [engine.load_model(p) for p in sorted((HERE / "models").glob("*.json"))]
    for m in models:
        if problems := engine.check(m):
            raise SystemExit(f"{m['id']}: {problems}")
    pkg = engine.package(models)
    golden = {
        "models": models,
        "seed": 20261219, "draws": 2000,
        "results": {m["id"]: engine.report(m) for m in [*models, pkg]},
    }
    (HERE / "golden.json").write_text(json.dumps(golden, indent=1, ensure_ascii=False) + "\n")
    print(f"wrote golden.json for {len(models)} models and their package")


if __name__ == "__main__":
    main()
