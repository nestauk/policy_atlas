"""Load metrics, written as CloudWatch Embedded Metric Format (EMF) lines.

In plain terms: the code says "one more model call", "this call was
throttled", "this wait took 3 s" through the three functions here. When the
environment variable ``METRICS_NAMESPACE`` is set, each call prints one JSON
line on standard output. CloudWatch Logs reads that line and turns it into a
metric (that is what "embedded metric format" means: no AWS call, no extra
package). Without the variable the functions do nothing, so tests and laptops
publish nothing.

Every metric is broken down by ``Environment`` (``METRICS_ENVIRONMENT``) and
only by the other dimensions named in the function signatures: small fixed
sets (provider, step, model tier, capability, outcome). A user, task, run or
worker id is never a dimension; those belong in log lines.
"""

from __future__ import annotations

import contextvars
import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

import structlog

#: The metric names the code uses.
Metric = Literal[
    # One request sent to a provider (a retry is another call).
    "provider.calls",
    # A request that failed, for any reason.
    "provider.errors",
    # A request the provider refused for its rate limit.
    "provider.throttles",
    # A request sent again after a failure.
    "provider.retries",
    # Seconds one request to a provider took, by its outcome.
    "provider.call_seconds",
    # A model call's tokens as the daily cap weighs them (sum a minute for the rate).
    "WeightedTokens",
    # Seconds a piece of work waited for a place in a shared pool or slot set (dimension Step).
    "pool.wait_seconds",
    # Places of a shared pool or slot set in use now (dimension Step).
    "pool.held",
    # A parentless run the queue accepted.
    "RunsStarted",
    # Parentless runs running now.
    "RunsRunning",
    # A run taken again from its last finished step (a lost worker or a deploy).
    "RunsResumed",
    # A model answer the provider stopped at the call's output cap.
    "model.calls_at_cap",
    # Seconds a model call waited for a place of its tier's shared limit.
    "model_limit.wait_seconds",
    # Places of a tier's shared limit held in this process now.
    "model_limit.held",
    # The account's weighted model tokens today (UTC), as last read.
    "WeightedTokensDay",
    # Seconds since that figure was read.
    "TokenDayAgeSeconds",
    # A parentless run that ended, by its end status (dimension Outcome).
    "RunsFinished",
    # Parentless runs waiting in the queue now.
    "RunsWaiting",
    # Parentless runs waiting or running, divided by the live processes that run walks.
    "RunsPerLiveWorker",
    # Seconds a run waited in the queue before its first claim.
    "QueueWaitSeconds",
    # Seconds from a run's start request to its first step (what the person sees first).
    "TimeToFirstEventSeconds",
]

#: Every dimension a metric line may carry. A user, task, run or worker id is
#: never one: each id value would make a metric of its own.
DIMENSIONS = frozenset({"Environment", "Provider", "Step", "Tier", "Capability", "Outcome"})

#: Who answered the call.
Provider = Literal["model", "embedding", "overton", "openalex", "crossref"]
#: How a call or attempt ended (``ok`` to ``timeout``), or a run's end status.
Outcome = Literal[
    "ok",
    "error",
    "throttled",
    "timeout",
    "succeeded",
    "degraded",
    "failed",
    "interrupted",
    "aborted",
]


def enabled() -> bool:
    """Whether metrics are published (``METRICS_NAMESPACE`` is set)."""
    return bool(os.environ.get("METRICS_NAMESPACE"))


def _emit(name: Metric, value: float, unit: str, dimensions: dict[str, str | None]) -> None:
    """Print one EMF line for one value, when ``METRICS_NAMESPACE`` is set."""
    if not dimensions.keys() <= DIMENSIONS:
        raise ValueError(f"not a metric dimension: {sorted(dimensions.keys() - DIMENSIONS)}")
    if not enabled():
        return
    namespace = os.environ["METRICS_NAMESPACE"]
    fields = {"Environment": os.environ.get("METRICS_ENVIRONMENT", "local")}
    fields.update({key: value for key, value in dimensions.items() if value is not None})
    line = {
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": namespace,
                    "Dimensions": [list(fields)],
                    "Metrics": [{"Name": name, "Unit": unit}],
                }
            ],
        },
        **fields,
        name: value,
    }
    # structlog's printer takes the same lock as every log line, so a metric
    # line is never cut into a log line written at the same moment.
    structlog.PrintLogger().msg(json.dumps(line, separators=(",", ":")))


def count(
    name: Metric,
    value: float = 1.0,
    *,
    provider: Provider | None = None,
    step: str | None = None,
    tier: str | None = None,
    capability: str | None = None,
    outcome: Outcome | None = None,
) -> None:
    """Add ``value`` to a counter.

    Args:
        name: The metric.
        value: How much to add.
        provider: Who answered the call.
        step: The model route's step name (a fixed list).
        tier: The model tier.
        capability: The capability the call served.
        outcome: How the call or run ended.
    """
    _emit(
        name,
        value,
        "Count",
        {
            "Provider": provider,
            "Step": step,
            "Tier": tier,
            "Capability": capability,
            "Outcome": outcome,
        },
    )


def gauge(
    name: Metric,
    value: float,
    *,
    provider: Provider | None = None,
    step: str | None = None,
    tier: str | None = None,
    capability: str | None = None,
) -> None:
    """Record the current level of something (how full a limit is, how old a figure is).

    Args:
        name: The metric.
        value: The level now.
        provider: Who the level is about.
        step: The step or pool the level is about (a fixed list).
        tier: The model tier.
        capability: The capability.
    """
    unit = "Seconds" if name.endswith("Seconds") else "Count"
    _emit(
        name,
        value,
        unit,
        {"Provider": provider, "Step": step, "Tier": tier, "Capability": capability},
    )


def timing(
    name: Metric,
    seconds: float,
    *,
    provider: Provider | None = None,
    step: str | None = None,
    tier: str | None = None,
    outcome: Outcome | None = None,
) -> None:
    """Record how long something took; each value is kept, so percentiles can be read.

    Args:
        name: The metric.
        seconds: The time taken.
        provider: Who answered the call.
        step: The model route's step name.
        tier: The model tier.
        outcome: How the call ended.
    """
    _emit(
        name,
        seconds,
        "Seconds",
        {"Provider": provider, "Step": step, "Tier": tier, "Outcome": outcome},
    )


#: For a run that has not shown its first step yet: when it was started, on
#: this process's monotonic clock. A list, so the walks under the run (which
#: copy the context) share it, and the first step of any of them empties it.
_first_event_due: contextvars.ContextVar[list[float] | None] = contextvars.ContextVar(
    "policy_atlas_first_event_due", default=None
)


@contextmanager
def first_event_clock(waited_s: float | None) -> Iterator[None]:
    """Time the run executed in this block to its first step, for ``TimeToFirstEventSeconds``.

    Args:
        waited_s: How long the run waited in the queue before this claim, or
            ``None`` when it was claimed before (a resumed run is not timed).
    """
    if waited_s is None:
        yield
        return
    token = _first_event_due.set([time.monotonic() - waited_s])
    try:
        yield
    finally:
        _first_event_due.reset(token)


def first_event() -> None:
    """Record ``TimeToFirstEventSeconds`` if this is the timed run's first step."""
    due = _first_event_due.get()
    try:
        started = due.pop() if due else None
    except IndexError:  # another walk of the run took it at the same moment
        return
    if started is not None:
        timing("TimeToFirstEventSeconds", time.monotonic() - started)
