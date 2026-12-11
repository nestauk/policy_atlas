"""The run status groups against the table's own check."""

import re

from policy_atlas.core import run_status
from policy_atlas.core.schema import capability_run


def test_active_and_ended_split_the_statuses_the_table_allows() -> None:
    (check,) = [c for c in capability_run.constraints if c.name == "ck_capr_status"]
    allowed = set(re.findall(r"'([a-z_]+)'", str(check.sqltext)))  # type: ignore[attr-defined]
    active, ended = set(run_status.ACTIVE), set(run_status.ENDED)
    assert active | ended == allowed == set(run_status.ALL)
    assert not active & ended
    assert set(run_status.WITH_RESULT) <= ended
