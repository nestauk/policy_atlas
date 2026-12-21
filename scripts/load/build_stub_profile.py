#!/usr/bin/env python3
"""Build the stub profile from real runs, and compare stub step times with real ones.

Run it from ``backend/`` with ``uv run python ../scripts/load/build_stub_profile.py ...``.

In plain words, the stub profile (``stub_profile.json``, read through ``STUB_PROFILE``)
says how long each kind of model, search or embedding call takes and how many tokens
it uses. Two sources:

- ``steps`` (reads ``DATABASE_URL``: no outside call, so use it first): every finished
  step stores a ``component.timing`` event with its wall time and token totals. This
  writes their quantiles by step into the profile's ``"steps"`` section, keeping the
  ``"calls"`` of ``--base``. A step is many calls, so these figures are for checking
  the stubs (``compare``), not for drawing one call's time.
- ``langfuse FILE``: a Langfuse export of observations (JSON list, ``{"data": [...]}``
  or one JSON object per line). Each model call is a generation with ``metadata.step``;
  its duration and its input and output tokens become that step's ``"calls"`` entry
  (calls that failed are left out). Steps with no traced call keep ``--base``'s entry.

``compare REAL STUB`` reads the ``"steps"`` of two files (real runs, then stub runs)
and prints each step's median wall time side by side; a step more than 25% apart is
marked, and the exit status is 1 if any is.

Quantiles are written at probabilities 0, 0.1, 0.25, 0.5, 0.75, 0.9, 0.99 and 1.
"""

# ruff: noqa: T201  (a script prints its report)
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROBABILITIES = (0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 0.99, 1.0)


def quantiles(values: Sequence[float]) -> list[list[float]]:
    """``[[p, value], ...]`` at :data:`PROBABILITIES`, straight lines between ranks."""
    ordered = sorted(values)
    out = []
    for p in PROBABILITIES:
        position = p * (len(ordered) - 1)
        low = int(position)
        high = min(low + 1, len(ordered) - 1)
        value = ordered[low] + (ordered[high] - ordered[low]) * (position - low)
        out.append([p, round(value, 3)])
    return out


def from_steps(rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The ``"steps"`` section from ``component.timing`` payloads of finished steps."""
    walls: dict[str, list[float]] = defaultdict(list)
    prompt: dict[str, list[float]] = defaultdict(list)
    completion: dict[str, list[float]] = defaultdict(list)
    for payload in rows:
        if payload.get("status") != "succeeded":
            continue
        step = payload.get("registry_component") or payload.get("component")
        walls[step].append(float(payload["wall_clock_s"]))
        usage = payload.get("usage_totals") or {}
        if usage:
            prompt[step].append(float(usage.get("prompt", 0)))
            completion[step].append(float(usage.get("completion", 0)))
    steps = {}
    for step, values in sorted(walls.items()):
        entry: dict[str, Any] = {"n": len(values), "wall_clock_s": quantiles(values)}
        if prompt[step]:
            entry["prompt_tokens"] = quantiles(prompt[step])
            entry["completion_tokens"] = quantiles(completion[step])
        steps[step] = entry
    return steps


def _seconds(observation: dict[str, Any]) -> float | None:
    if isinstance(observation.get("latency"), int | float):
        return float(observation["latency"])
    start, end = observation.get("startTime"), observation.get("endTime")
    if not (start and end):
        return None
    parse = lambda text: datetime.fromisoformat(text.replace("Z", "+00:00"))  # noqa: E731
    return (parse(end) - parse(start)).total_seconds()


def _tokens(observation: dict[str, Any], kind: str) -> float | None:
    details = observation.get("usageDetails") or {}
    usage = observation.get("usage") or {}
    legacy = {"input": "promptTokens", "output": "completionTokens"}[kind]
    for value in (details.get(kind), usage.get(kind), usage.get(legacy)):
        if isinstance(value, int | float):
            return float(value)
    return None


def from_langfuse(observations: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """``"calls"`` entries for each route step from traced model calls."""
    seconds: dict[str, list[float]] = defaultdict(list)
    tokens: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for observation in observations:
        step = (observation.get("metadata") or {}).get("step")
        if not step or observation.get("level") == "ERROR":
            continue
        duration = _seconds(observation)
        if duration is None:
            continue
        seconds[step].append(duration)
        for kind in ("input", "output"):
            count = _tokens(observation, kind)
            if count is not None:
                tokens[step][kind].append(count)
    calls = {}
    for step, values in sorted(seconds.items()):
        entry: dict[str, Any] = {
            "measured": True, "n": len(values), "duration_s": quantiles(values)
        }
        for kind in ("input", "output"):
            if tokens[step][kind]:
                entry[f"{kind}_tokens"] = quantiles(tokens[step][kind])
        calls[step] = entry
    return calls


def read_observations(path: Path) -> list[dict[str, Any]]:
    """A Langfuse export: a JSON list, ``{"data": [...]}``, or one object per line."""
    text = path.read_text(encoding="utf-8").strip()
    if text.startswith("["):
        return list(json.loads(text))
    if text.startswith("{") and "\n" not in text:
        data = json.loads(text)
        return list(data.get("data", [data]))
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def read_timing_rows(database_url: str, since: str | None) -> list[dict[str, Any]]:
    """``component.timing`` payloads from the database, newer than ``since`` if given."""
    from sqlalchemy import create_engine, text

    query = "SELECT payload FROM event_log WHERE event_type = 'component.timing'"
    if since:
        query += " AND occurred_at >= :since"
    with create_engine(database_url).connect() as conn:
        return [row[0] for row in conn.execute(text(query), {"since": since})]


def compare(real: dict[str, Any], stub: dict[str, Any], *, tolerance: float = 0.25) -> int:
    """Print each step's median wall time, real against stub; 1 if any is too far apart."""
    worst = 0
    for step in sorted(set(real) & set(stub)):
        r = dict(map(tuple, real[step]["wall_clock_s"]))[0.5]
        s = dict(map(tuple, stub[step]["wall_clock_s"]))[0.5]
        apart = abs(s - r) > tolerance * r
        worst |= apart
        print(f"{'FAR ' if apart else 'ok  '} {step:24} real {r:9.1f} s   stub {s:9.1f} s")
    for step in sorted(set(real) ^ set(stub)):
        print(f"--   {step:24} only in {'real' if step in real else 'stub'} runs")
    return int(worst)


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and build or compare."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    steps = commands.add_parser("steps", help="step quantiles from the database (default)")
    steps.add_argument("--since", help="only steps that ended after this time (ISO 8601)")
    langfuse = commands.add_parser("langfuse", help="call quantiles from a Langfuse export")
    langfuse.add_argument("export", type=Path)
    for sub in (steps, langfuse):
        sub.add_argument("--base", type=Path, default=HERE / "stub_profile.json")
        sub.add_argument("--out", type=Path, required=True)
    check = commands.add_parser("compare", help="real against stub step medians")
    check.add_argument("real", type=Path)
    check.add_argument("stub", type=Path)
    args = parser.parse_args(argv)
    if args.command == "compare":
        return compare(
            json.loads(args.real.read_text())["steps"], json.loads(args.stub.read_text())["steps"]
        )
    profile = json.loads(args.base.read_text(encoding="utf-8"))
    if args.command == "langfuse":
        calls = from_langfuse(read_observations(args.export))
        profile["calls"] = {**profile["calls"], **calls}
        profile["source"] = f"Langfuse export {args.export.name} for {len(calls)} steps; " + str(
            profile.get("source", "")
        )
    else:
        profile["steps"] = from_steps(read_timing_rows(os.environ["DATABASE_URL"], args.since))
    args.out.write_text(json.dumps(profile, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
