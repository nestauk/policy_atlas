"""The table of output caps and the caps the call sites send must agree."""

from __future__ import annotations

import importlib
import re
from pathlib import Path

from policy_atlas.core.output_caps import OUTPUT_CAPS

_SRC = Path(__file__).resolve().parents[2] / "src" / "policy_atlas"
_CAP_CONSTANT = re.compile(r"^([A-Z_]*MAX_OUTPUT_TOKENS[A-Z_]*)\s*(?::\s*int)?\s*=", re.MULTILINE)


def _cap_constants() -> set[str]:
    """Every module-level ``..._MAX_OUTPUT_TOKENS`` constant in the source, as ``module.NAME``."""
    found: set[str] = set()
    for path in _SRC.rglob("*.py"):
        module = ".".join(path.relative_to(_SRC).with_suffix("").parts)
        found.update(f"{module}.{name}" for name in _CAP_CONSTANT.findall(path.read_text()))
    return found


def test_every_cap_constant_has_a_row_in_the_table_and_no_row_is_stale() -> None:
    rows = {site for site, cap in OUTPUT_CAPS.items() if cap is not None}
    assert _cap_constants() == rows


def test_every_cap_constant_equals_its_row() -> None:
    for site, cap in OUTPUT_CAPS.items():
        if cap is None:
            continue
        module, name = site.rsplit(".", 1)
        value = getattr(importlib.import_module(f"policy_atlas.{module}"), name)
        assert value == cap, site
