"""Build explorer.html: the page template with engine.js and golden.json inlined.

Run ``python3 export.py`` first so golden.json is fresh.

Usage: ``python3 build_explorer.py``
"""

from pathlib import Path

HERE = Path(__file__).parent

page = (HERE / "explorer_template.html").read_text()
golden = (HERE / "golden.json").read_text().replace("</", "<\\/")  # keep "</script>" out of the data
page = page.replace("/*ENGINE*/", (HERE / "engine.js").read_text()).replace("/*GOLDEN*/", golden)
(HERE / "explorer.html").write_text(page)
print(f"wrote explorer.html ({len(page) // 1024} KB)")
