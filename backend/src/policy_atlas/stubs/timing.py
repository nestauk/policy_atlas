"""How long a stub call takes, how many tokens it reports, and how it fails.

In plain words: a *profile* is a JSON file that says, for each kind of call
(a model route step such as ``screen_abstract``, ``search.openalex``,
``search.overton`` or ``embed``), how long real calls of that kind took and
how many tokens they used. Each is a list of quantiles: ``[[0, 0.4], [0.5,
1.1], [0.9, 3.8], [1, 13.3]]`` means "the fastest call took 0.4 s, half took
under 1.1 s, nine in ten under 3.8 s, the slowest 13.3 s". A stub call draws a
random number, reads the duration at that point of the list (straight lines
between the points), and waits that long. A ``"*"`` entry covers any kind the
file does not name; a kind with neither takes no time.

Fault switches (environment variables, read once when the process starts):

- ``STUB_FAULT_THROTTLE_RATE``: share of model calls the "provider" refuses
  for its rate limit (HTTP 429). Half carry a ``Retry-After`` header, half do
  not, so both paths of the retry layer run.
- ``STUB_FAULT_TIMEOUT_RATE``: share of model calls that hang until the
  step's own timeout and then fail as a timed-out request does.
- ``STUB_FAULT_SLOW_FACTOR``: every wait is multiplied by this (1 = normal).

The faults are the provider's own error types, raised inside the one retry
layer (``core.tracing.traced_attempts``), so a stub throttle is waited out and
retried exactly as a real one would be.
"""

from __future__ import annotations

import json
import math
import random
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

import openai

from policy_atlas.core import tracing
from policy_atlas.core.model_routes import route
from policy_atlas.core.usage import TokenUsage

PROFILE_ENV = "STUB_PROFILE"
THROTTLE_ENV = "STUB_FAULT_THROTTLE_RATE"
TIMEOUT_ENV = "STUB_FAULT_TIMEOUT_RATE"
SLOW_ENV = "STUB_FAULT_SLOW_FACTOR"
SEED_ENV = "STUB_SEED"

#: The ``Retry-After`` a stub throttle asks for, in seconds, when it carries one.
RETRY_AFTER_S = 1
#: The address the stub errors name: the Responses endpoint, the only one the app calls.
_RESPONSES_URL = "https://stub-provider.invalid/v1/responses"

type Quantiles = tuple[tuple[float, float], ...]


# The OpenAI client's errors hold the HTTP request and response they came from.
# These stand-ins carry what the errors and the retry layer read, so this module
# needs no HTTP client (only the live transports import one).
@dataclass(frozen=True)
class _Request:
    method: str = "POST"
    url: str = _RESPONSES_URL


@dataclass(frozen=True)
class _Response:
    status_code: int
    headers: dict[str, str]
    request: _Request = _Request()


@dataclass(frozen=True)
class Draw:
    """One stub call's drawn duration and token counts."""

    duration_s: float
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class CallProfile:
    """Quantiles for one kind of call; token quantiles are absent for searches."""

    duration_s: Quantiles
    input_tokens: Quantiles | None = None
    output_tokens: Quantiles | None = None


@dataclass(frozen=True)
class Profile:
    """The recorded behaviour of every kind of call.

    Args:
        calls: Kind of call (route step, ``search.<provider>``, ``embed`` or
            ``*``) to its quantiles.
    """

    calls: Mapping[str, CallProfile]

    def draw(self, kind: str, rand: Callable[[], float]) -> Draw:
        """Draw one call's duration and tokens.

        Args:
            kind: The kind of call.
            rand: Returns a number in [0, 1); one draw is made for each quantity.

        Returns:
            The draw; all zero when the profile names neither ``kind`` nor ``*``.
        """
        call = self.calls.get(kind) or self.calls.get("*")
        if call is None:
            return Draw(0.0, 0, 0)
        return Draw(
            duration_s=_at(call.duration_s, rand()),
            input_tokens=round(_at(call.input_tokens, rand())) if call.input_tokens else 0,
            output_tokens=round(_at(call.output_tokens, rand())) if call.output_tokens else 0,
        )


def _at(quantiles: Quantiles, u: float) -> float:
    """Read a quantile list at probability ``u``, with straight lines between its points."""
    for (p0, v0), (p1, v1) in zip(quantiles, quantiles[1:], strict=False):
        if u <= p1:
            return v0 if p1 == p0 else v0 + (v1 - v0) * (u - p0) / (p1 - p0)
    return quantiles[-1][1]


def _quantiles(raw: Any, where: str) -> Quantiles:
    """Check one quantile list: pairs from probability 0 to 1, values never falling."""
    if not isinstance(raw, list) or len(raw) < 2:
        raise ValueError(f"{where}: a list of at least two [probability, value] pairs")
    pairs: list[tuple[float, float]] = []
    for item in raw:
        if not (isinstance(item, list) and len(item) == 2) or not all(
            isinstance(x, int | float) and not isinstance(x, bool) for x in item
        ):
            raise ValueError(f"{where}: each entry is [probability, value], got {item!r}")
        pairs.append((float(item[0]), float(item[1])))
    if pairs[0][0] != 0 or pairs[-1][0] != 1:
        raise ValueError(f"{where}: the probabilities must start at 0 and end at 1")
    for (p0, v0), (p1, v1) in zip(pairs, pairs[1:], strict=False):
        if p1 < p0 or v1 < v0 or v0 < 0:
            raise ValueError(f"{where}: probabilities and values must not fall or go below 0")
    return tuple(pairs)


def load_profile(path: Path) -> Profile:
    """Read and check a profile file.

    Args:
        path: The JSON file: ``{"calls": {kind: {"duration_s": [...],
            "input_tokens": [...], "output_tokens": [...]}}}``. Other keys
            (``source``, ``measured``, notes) are for people and are ignored.

    Returns:
        The profile.

    Raises:
        ValueError: The file does not have that shape; the message names the place.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    calls = data.get("calls") if isinstance(data, dict) else None
    if not isinstance(calls, dict) or not calls:
        raise ValueError(f"{path}: needs a non-empty \"calls\" object")
    parsed: dict[str, CallProfile] = {}
    for kind, entry in calls.items():
        if not isinstance(entry, dict) or "duration_s" not in entry:
            raise ValueError(f"{path}: calls.{kind} needs \"duration_s\"")
        tokens = {
            key: _quantiles(entry[key], f"{path}: calls.{kind}.{key}")
            for key in ("input_tokens", "output_tokens")
            if key in entry
        }
        parsed[kind] = CallProfile(
            duration_s=_quantiles(entry["duration_s"], f"{path}: calls.{kind}.duration_s"),
            **tokens,
        )
    return Profile(parsed)


@dataclass(frozen=True)
class Faults:
    """The fault switches (see the module docstring)."""

    throttle_rate: float = 0.0
    timeout_rate: float = 0.0
    slow_factor: float = 1.0


def faults_from_env(env: Mapping[str, str]) -> Faults:
    """Read and check the fault switches.

    Args:
        env: The environment.

    Returns:
        The switches; unset ones keep their "no fault" value.

    Raises:
        ValueError: A switch is not a number in its range; the message names it.
    """

    def number(name: str, default: float, low: float, high: float | None) -> float:
        raw = env.get(name, "").strip()
        if not raw:
            return default
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(f"{name} must be a number, got {raw!r}") from None
        if not math.isfinite(value) or value < low or (high is not None and value >= high):
            bound = f"from {low} up to (not including) {high}" if high else f"{low} or more"
            raise ValueError(f"{name} must be {bound}, got {raw!r}")
        return value

    rates = (number(THROTTLE_ENV, 0.0, 0.0, 1.0), number(TIMEOUT_ENV, 0.0, 0.0, 1.0))
    if sum(rates) >= 1.0:
        raise ValueError(f"{THROTTLE_ENV} and {TIMEOUT_ENV} together must stay under 1")
    return Faults(*rates, slow_factor=number(SLOW_ENV, 1.0, 1.0, None))


def throttle_error(*, retry_after_s: int | None) -> openai.RateLimitError:
    """The error a provider's rate limit raises (HTTP 429), as the OpenAI client builds it.

    Args:
        retry_after_s: The ``Retry-After`` header's seconds, or ``None`` for no header.
    """
    headers = {} if retry_after_s is None else {"retry-after": str(retry_after_s)}
    response = _Response(status_code=429, headers=headers)
    return openai.RateLimitError(
        "stub: rate limit reached", response=cast(Any, response), body=None
    )


def timeout_error() -> openai.APITimeoutError:
    """The error a request that ran past its timeout raises."""
    return openai.APITimeoutError(request=cast(Any, _Request()))


Fault = Literal["throttle", "throttle_retry_after", "timeout"]


class StubClock:
    """Makes stub calls take recorded time, report tokens and fail on the switches.

    Args:
        profile: The recorded durations and tokens.
        faults: The fault switches.
        seed: Seed for the random draws, so a run can be repeated.
        rand: Returns a number in [0, 1); replaces the seeded draws (tests).
        sleep: Waits; tests pass one that only records.
        timeout_for: A route step's request timeout, for a stub timeout.
    """

    def __init__(
        self,
        profile: Profile,
        faults: Faults | None = None,
        *,
        seed: int | None = None,
        rand: Callable[[], float] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        timeout_for: Callable[[str], float] | None = None,
    ) -> None:
        self.profile = profile
        self.faults = faults or Faults()
        self._random = random.Random(seed)
        self._lock = threading.Lock()
        self._own_rand = rand
        self._sleep = sleep
        self._timeout_for = timeout_for or (lambda step: route().timeout_for(step))

    def _rand(self) -> float:
        if self._own_rand is not None:
            return self._own_rand()
        with self._lock:
            return self._random.random()

    def wait(self, kind: str) -> Draw:
        """Wait for one call of ``kind`` (a search or an embedding: no faults).

        Args:
            kind: The kind of call.

        Returns:
            The draw that was waited for.
        """
        draw = self.profile.draw(kind, self._rand)
        self._sleep(draw.duration_s * self.faults.slow_factor)
        return draw

    def _fault(self) -> Fault | None:
        u = self._rand()
        if u < self.faults.throttle_rate:
            return "throttle_retry_after" if u < self.faults.throttle_rate / 2 else "throttle"
        if u < self.faults.throttle_rate + self.faults.timeout_rate:
            return "timeout"
        return None

    def model_call[T](self, step: str, call: Callable[[], T], *, usage: bool) -> T:
        """Run one stub model call through the retry layer, with its wait and faults.

        Args:
            step: The model route step.
            call: The stub's own answer.
            usage: Whether ``call`` returns ``(answer, usage)``; the usage is then
                replaced by the drawn token counts.

        Returns:
            The stub's answer, with drawn usage when ``usage`` is true.
        """

        def attempt() -> T:
            fault = self._fault()
            if fault == "timeout":
                self._sleep(self._timeout_for(step))
                raise timeout_error()
            if fault is not None:
                raise throttle_error(
                    retry_after_s=RETRY_AFTER_S if fault == "throttle_retry_after" else None
                )
            draw = self.wait(step)
            result = call()
            if not usage:
                return result
            answer: Any = cast(tuple[Any, Any], result)[0]
            tokens = TokenUsage(
                prompt=draw.input_tokens,
                completion=draw.output_tokens,
                total=draw.input_tokens + draw.output_tokens,
            )
            return cast(T, (answer, tokens))

        return tracing.traced_attempts(
            None, name=f"stub.{step}", step=step, call=attempt, sleep=self._sleep
        )
