"""Stub calls that take recorded time, report recorded tokens and fail as a provider fails."""

from __future__ import annotations

import json
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from policy_atlas.core import tracing
from policy_atlas.core.usage import TokenUsage
from policy_atlas.stubs.load import load_test_backends
from policy_atlas.stubs.timing import (
    CallProfile,
    Faults,
    Profile,
    StubClock,
    faults_from_env,
    load_profile,
    throttle_error,
    timeout_error,
)

_REPO = Path(__file__).resolve().parents[3]
_COMMITTED_PROFILE = _REPO / "scripts" / "load" / "stub_profile.json"
_FIXED = Profile(
    {
        "screen_abstract": CallProfile(
            duration_s=((0, 2.5), (1, 2.5)),
            input_tokens=((0, 1200), (1, 1200)),
            output_tokens=((0, 90), (1, 90)),
        )
    }
)


def _rand(*values: float) -> Callable[[], float]:
    """Hand out the given draws in order, then 0.5 for ever."""
    queue: Iterator[float] = iter(values)
    return lambda: next(queue, 0.5)


def _answer() -> tuple[str, TokenUsage | None]:
    return "verdict", None


def test_a_stub_call_waits_for_its_drawn_time_and_reports_the_profiles_tokens() -> None:
    slept: list[float] = []
    clock = StubClock(_FIXED, sleep=slept.append)

    answer, usage = clock.model_call("screen_abstract", _answer, usage=True)

    assert answer == "verdict"
    assert slept == [2.5]
    assert usage == TokenUsage(prompt=1200, completion=90, total=1290)


def test_a_draw_reads_the_quantile_list_with_straight_lines_between_points() -> None:
    profile = Profile({"*": CallProfile(duration_s=((0, 1.0), (0.5, 2.0), (1, 10.0)))})

    durations = [profile.draw("any", _rand(u)).duration_s for u in (0.0, 0.25, 0.5, 0.75, 1.0)]

    assert durations == [1.0, 1.5, 2.0, 6.0, 10.0]


def test_a_throttle_with_retry_after_is_classed_as_a_throttle_and_waited_out() -> None:
    slept: list[float] = []
    # First attempt: a throttle carrying Retry-After; second: an answer.
    clock = StubClock(
        _FIXED, Faults(throttle_rate=0.5), rand=_rand(0.1, 0.9), sleep=slept.append
    )

    answer, _ = clock.model_call("screen_abstract", _answer, usage=True)

    error = throttle_error(retry_after_s=1)
    assert tracing.failure_kind(error) == "throttle"
    assert tracing.retry_after_s(error) == 1.0
    assert answer == "verdict"
    assert slept == [1.0, 2.5]


def test_a_throttle_without_retry_after_is_classed_as_a_throttle_and_retried() -> None:
    slept: list[float] = []
    clock = StubClock(
        _FIXED, Faults(throttle_rate=0.5), rand=_rand(0.3, 0.9), sleep=slept.append
    )

    answer, _ = clock.model_call("screen_abstract", _answer, usage=True)

    error = throttle_error(retry_after_s=None)
    assert tracing.failure_kind(error) == "throttle"
    assert tracing.retry_after_s(error) is None
    assert answer == "verdict"
    assert len(slept) == 2 and slept[-1] == 2.5


def test_a_timeout_hangs_for_the_steps_timeout_then_is_retried_as_transient() -> None:
    slept: list[float] = []
    clock = StubClock(
        _FIXED,
        Faults(timeout_rate=0.5),
        rand=_rand(0.1, 0.9),
        sleep=slept.append,
        timeout_for=lambda step: 60.0,
    )

    answer, _ = clock.model_call("screen_abstract", _answer, usage=True)

    assert tracing.failure_kind(timeout_error()) == "transient"
    assert answer == "verdict"
    assert slept[0] == 60.0 and slept[-1] == 2.5 and len(slept) == 3


def test_the_slow_factor_stretches_every_wait() -> None:
    slept: list[float] = []
    clock = StubClock(_FIXED, Faults(slow_factor=3.0), sleep=slept.append)

    clock.model_call("screen_abstract", _answer, usage=True)

    assert slept == [7.5]


def test_without_a_profile_there_is_no_load_test_bundle_and_the_stubs_stay_instant() -> None:
    assert load_test_backends({}) is None


@pytest.mark.parametrize(
    ("env", "named"),
    [
        ({"STUB_FAULT_THROTTLE_RATE": "lots"}, "STUB_FAULT_THROTTLE_RATE"),
        ({"STUB_FAULT_TIMEOUT_RATE": "1.5"}, "STUB_FAULT_TIMEOUT_RATE"),
        ({"STUB_FAULT_SLOW_FACTOR": "0.5"}, "STUB_FAULT_SLOW_FACTOR"),
        ({"STUB_FAULT_SLOW_FACTOR": "inf"}, "STUB_FAULT_SLOW_FACTOR"),
    ],
)
def test_a_bad_fault_switch_stops_the_start_with_a_message_naming_it(
    env: dict[str, str], named: str
) -> None:
    with pytest.raises(ValueError, match=named):
        faults_from_env(env)


def test_a_fault_switch_without_a_profile_stops_the_start() -> None:
    with pytest.raises(ValueError, match="STUB_FAULT_THROTTLE_RATE needs STUB_PROFILE"):
        load_test_backends({"STUB_FAULT_THROTTLE_RATE": "0.1"})


def test_a_profile_whose_quantiles_fall_is_refused_with_its_place(tmp_path: Path) -> None:
    path = tmp_path / "profile.json"
    path.write_text(json.dumps({"calls": {"embed": {"duration_s": [[0, 3], [1, 1]]}}}))

    with pytest.raises(ValueError, match="calls.embed.duration_s"):
        load_profile(path)


def test_the_committed_profile_loads_and_covers_every_route_step() -> None:
    routes = tomllib.loads((_REPO / "backend/src/policy_atlas/model_routes.toml").read_text())

    profile = load_profile(_COMMITTED_PROFILE)

    missing = set(routes["steps"]) - set(profile.calls)
    assert missing == set()
    assert {"embed", "fetch", "search.openalex", "search.overton", "*"} <= set(profile.calls)
