"""Build the cost-benefit explorer.

- ``explorer.html``: the stand-alone page (template + engine.js + golden.json inlined).
- The explorer section of ``../../vision.html``: ``explorer_section.html`` with engine.js and the
  models inlined, written between the ``<!--CBX:START-->`` and ``<!--CBX:END-->`` markers.

Run ``python3 export.py`` first so golden.json is fresh.

Usage: ``python3 build_explorer.py``
"""

import json
from pathlib import Path

HERE = Path(__file__).parent
ENGINE = (HERE / "engine.js").read_text()
GOLDEN = json.loads((HERE / "golden.json").read_text())


def data(obj: object) -> str:
    """JSON safe to put inside a <script> element."""
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


page = (HERE / "explorer_template.html").read_text()
page = page.replace("/*ENGINE*/", ENGINE).replace("/*GOLDEN*/", data(GOLDEN))
(HERE / "explorer.html").write_text(page)
print(f"wrote explorer.html ({len(page) // 1024} KB)")

models_only = {k: GOLDEN[k] for k in ("models", "draws", "seed")}
section = (HERE / "explorer_section.html").read_text()
section = section.replace("/*ENGINE*/", ENGINE).replace("/*GOLDEN*/", data(models_only))
vision_path = HERE.parent.parent / "vision.html"
vision = vision_path.read_text()
start, end = "<!--CBX:START-->", "<!--CBX:END-->"
head, rest = vision.split(start)
_, tail = rest.split(end)
vision_path.write_text(f"{head}{start}\n{section}\n{end}{tail}")
print(f"wrote the explorer into vision.html ({len(section) // 1024} KB)")
