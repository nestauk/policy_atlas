"""Load metrics: the calls the code makes, so a later change can publish them.

In plain terms: the code says "one more model call", "this call was
throttled", "this wait took 3 s" through the three functions here. Today they
do nothing. A later change makes them publish to Amazon CloudWatch (in the
embedded metric format, EMF: metric lines written to the log) without touching
the callers.

Every metric is broken down only by the dimensions named in the function
signatures: small fixed sets (provider, step, model tier, capability,
outcome). A user, task, run or worker id is never a dimension; those belong in
log lines.
"""

from __future__ import annotations

from typing import Literal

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
    # An event number that was taken by another writer, so the append read again.
    "events.number_retries",
    # Seconds a model call waited for a place of its tier's shared limit.
    "model_limit.wait_seconds",
    # Places of a tier's shared limit held in this process now.
    "model_limit.held",
    # The account's weighted model tokens today (UTC), as last read.
    "WeightedTokensDay",
    # Seconds since that figure was read.
    "TokenDayAgeSeconds",
]

#: Who answered the call.
Provider = Literal["model", "embedding", "overton", "openalex", "crossref"]
#: How the call or attempt ended.
Outcome = Literal["ok", "error", "throttled", "timeout"]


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
    """Add ``value`` to a counter. Does nothing yet.

    Args:
        name: The metric.
        value: How much to add.
        provider: Who answered the call.
        step: The model route's step name (a fixed list).
        tier: The model tier.
        capability: The capability the call served.
        outcome: How the call ended.
    """


def gauge(
    name: Metric,
    value: float,
    *,
    provider: Provider | None = None,
    tier: str | None = None,
    capability: str | None = None,
) -> None:
    """Record the current level of something (how full a limit is). Does nothing yet.

    Args:
        name: The metric.
        value: The level now.
        provider: Who the level is about.
        tier: The model tier.
        capability: The capability.
    """


def timing(
    name: Metric,
    seconds: float,
    *,
    provider: Provider | None = None,
    step: str | None = None,
    tier: str | None = None,
    outcome: Outcome | None = None,
) -> None:
    """Record how long something took, so percentiles can be read. Does nothing yet.

    Args:
        name: The metric.
        seconds: The time taken.
        provider: Who answered the call.
        step: The model route's step name.
        tier: The model tier.
        outcome: How the call ended.
    """
