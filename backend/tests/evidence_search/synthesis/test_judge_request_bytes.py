"""The Evidence search grounding-judge request stays byte-for-byte what it was.

Options scoping adds document fields to its own judge envelope; nothing it adds
may reach the request Evidence search sends.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from policy_atlas.evidence_search.synthesis.grounding_judge import (
    build_envelope,
    build_judge_messages,
)

_FIXTURE = Path(__file__).parent / "data" / "judge_request_fixed_envelope.json"


def judge_request() -> str:
    """The judge messages for one fixed Evidence search envelope, as stored bytes."""
    envelope: dict[str, Any] = build_envelope(
        claims=[
            {
                "claim_id": "c1",
                "claim_type": "chunk",
                "text": "Bus use fell by 12% after the fare rise.",
                "citations": [
                    {
                        "chunk_id": "11111111-1111-1111-1111-111111111111",
                        "quote": "Bus use fell by 12%",
                    }
                ],
            }
        ],
        chunks=[
            {
                "chunk_record_id": "11111111-1111-1111-1111-111111111111",
                "segmentation_policy": "paragraphs_v2",
                "text_basis": "full_text",
                "content": "Bus use fell by 12% in the year after fares rose (£ figures).",
            }
        ],
        section_prose="Bus use fell by 12% after the fare rise.",
        span_map=[{"claim_id": "c1", "start": 0, "end": 40}],
        intent="What happens to bus use when fares rise?",
        section_focus="Effects on use",
    )
    return json.dumps(build_judge_messages(envelope), ensure_ascii=False, indent=1) + "\n"


def test_the_evidence_search_judge_request_is_byte_identical_to_the_stored_one() -> None:
    assert judge_request().encode() == _FIXTURE.read_bytes()
