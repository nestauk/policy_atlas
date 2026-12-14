"""The template-keyed section writer (task 044, owner ruling 2026-09-09 — option 2).

One writer, one shared core, a preamble per output kind. The Evidence search
report's assembled prompt is pinned byte for byte to its current version
(``synthesise_section_v13``).
"""

from __future__ import annotations

import hashlib

import pytest

from policy_atlas.evidence_search.synthesis import section_prompt as sb

# sha256 of SECTION_SYSTEM_PROMPT as pinned for synthesise_section_v13, with and
# without the v8 priority block. Recorded from the live module, not retyped.
_V13_SHA256 = "abb28829cf2cfd9b98937d0efa7dafb50d5792019414da7e43a4db10adab6738"
_V13_WITH_PRIORITY_SHA256 = "3da6e717ceed56310378fa55db3e1817055380b5efc8ad9786d41964983ad478"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_section_system_prompt_report_is_byte_identical_to_v13() -> None:
    assert _sha(sb.SECTION_SYSTEM_PROMPT) == _V13_SHA256
    assert _sha(sb._section_system_prompt({})) == _V13_SHA256
    assert _sha(sb._section_system_prompt({"template": "report"})) == _V13_SHA256
    assert _sha(sb._section_system_prompt({"priority_block_active": True})) == (
        _V13_WITH_PRIORITY_SHA256
    )


def test_unknown_template_fails_closed() -> None:
    with pytest.raises(ValueError, match="unknown synthesis template"):
        sb._section_system_prompt({"template": "profile"})
