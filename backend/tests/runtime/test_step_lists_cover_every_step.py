"""Every step the harness registers is named by a per-step test list, or exempt.

The per-step test files run each step in their list through "holds no
connection during its calls" and the cut-and-run-again tests. A step added to
the harness and to no list would ship without either; this test fails then.
"""

from __future__ import annotations

from policy_atlas.runtime import harness
from tests.evidence_search import test_report_steps_rerun, test_shared_steps_rerun
from tests.options_scoping import (
    test_assessment_steps_rerun,
    test_baseline_steps_rerun,
    test_longlist_steps_rerun,
)
from tests.theory_of_change import test_steps_rerun as test_toc_steps_rerun

#: Steps tested by their own named tests beside a file's list.
_TESTED_BESIDE_A_LIST = {
    # test_assessment_steps_rerun runs it with its list: ``[*_STEPS, "scoping_report"]``.
    "scoping_report",
    # test_longlist_steps_rerun: the intervention profile's own tests.
    "extract_interventions",
}

#: Steps that make no slow call (one short read or write), so nothing to hold a
#: connection across; each still has a cut-and-run-again test.
_EXEMPT = {
    # Copies the linked tasks' documents in one short write.
    "inherit",
    # Counts the assessment run's options by how they ended, in one short read.
    "assess_options",
}

#: Graph nodes that are not steps: the entry router, the end, and LangGraph's start.
_NOT_STEPS = {"__start__", "dispatch", "finish"}


def test_every_registered_step_is_in_a_step_list_or_exempt() -> None:
    listed = {
        *test_shared_steps_rerun._STEPS,
        *test_report_steps_rerun._STEPS,
        *test_longlist_steps_rerun._STEPS,
        *test_baseline_steps_rerun._STEPS,
        *test_assessment_steps_rerun._STEPS,
        *test_toc_steps_rerun._STEPS,
    }
    registered = set(harness.build_graph().nodes) - _NOT_STEPS
    assert listed | _TESTED_BESIDE_A_LIST | _EXEMPT == registered
