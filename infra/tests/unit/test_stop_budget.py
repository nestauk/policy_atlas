"""The stop-time budget, written in three places, read back as one chain.

When the container is told to stop it has the stop time-out (here) before it is
killed. Inside it the backend waits for its runs' step ends, then sends its
last traces, and the web server closes within its graceful time. A change to
one number must not break the chain: step-end wait + trace flush < graceful
time < stop time-out.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _number(path: Path, pattern: str) -> float:
    found = re.search(pattern, path.read_text())
    assert found is not None, f"{pattern!r} not found in {path}"
    return float(found.group(1))


def test_the_step_end_wait_and_the_flush_fit_inside_the_graceful_time_inside_the_stop_time() -> None:
    step_end_wait = _number(
        REPO_ROOT / "backend/src/policy_atlas/runtime/worker.py",
        r"STOP_SIGNAL_STEP_END_S = ([\d.]+)",
    )
    flush = _number(
        REPO_ROOT / "backend/src/policy_atlas/core/otel.py", r"SHUTDOWN_FLUSH_S = ([\d.]+)"
    )
    graceful = _number(REPO_ROOT / "backend/Dockerfile", r'"--timeout-graceful-shutdown", "(\d+)"')
    stop = _number(
        REPO_ROOT / "infra/infra/policy_atlas_stack.py",
        r"STOP_TIMEOUT = Duration\.seconds\((\d+)\)",
    )

    assert step_end_wait + flush < graceful < stop
