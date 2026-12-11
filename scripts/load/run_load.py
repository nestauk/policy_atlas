#!/usr/bin/env python3
"""Start many runs against a Policy Atlas address and record how each one went.

Run it from ``backend/`` with ``uv run python ../scripts/load/run_load.py ...`` (it
uses the backend's own ``httpx``, and ``boto3`` to renew sign-in tokens).

What it does, in plain words: it signs in as the test users in a tokens file (made
by ``make_test_users.py``), and for each run it creates a task, opens the task's
event stream, answers the Task Agent until the plan is approved (waiting on that
stream for each turn to end before sending the next), presses Start and reads the
stream until the run ends. An Options scoping run confirms its baseline when asked,
so it goes on to build the longlist; a Theory of change run ends when the check that
follows its draft ends. One row for each run goes to a CSV file (columns below). It
never prints a token.

Three ways to set the load (``--mix`` sets the share of each capability,
``es=80,os=10,toc=10`` by default):

- ``--runs N``: start N runs at once and wait for them all.
- ``--hold N --minutes M``: keep N runs going for M minutes (a new one starts when
  one ends), then wait for the last ones.
- ``--ramp A B --minutes M``: go from A runs at once to B over M minutes.

With ``--previous STEP.csv`` it then prints the "steady" check against the step
before (the ``steady`` command does the same for two files already written).

CSV columns: ``capability``; ``user`` (the test user's label); ``task_id``;
``run_id`` (the first walk); ``start_accepted_at`` (UTC, when Start answered);
``queue_wait_s`` (``first_claimed_at - started_at`` of the first walk: the wait for
a worker); ``time_to_first_event_s`` (from Start's answer to the first progress
frame on the stream); ``wall_time_s`` (from Start's answer to the end of the run,
follow-ons included); ``outcome`` (``succeeded``, ``degraded``, ``failed``,
``aborted``, ``timeout``, ``start_refused`` or ``error``); ``error`` (a short
reason); ``resumes`` (``run.resumed`` frames seen); ``reconnects`` (times the
stream had to be opened again).
"""

# ruff: noqa: T201  (a script prints its report)
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

CAPABILITIES = {"es": "evidence_search", "os": "options_scoping", "toc": "theory_of_change"}
QUESTIONS = {
    "evidence_search": "What helps young people who are out of work find jobs?",
    "options_scoping": "How can a city council cut youth unemployment?",
    "theory_of_change": "Mentoring young people into work reduces unemployment in Leeds",
}
COLUMNS = (
    "capability", "user", "task_id", "run_id", "start_accepted_at", "queue_wait_s",
    "time_to_first_event_s", "wall_time_s", "outcome", "error", "resumes", "reconnects",
)
TERMINAL = {"succeeded", "degraded", "failed", "aborted", "interrupted"}
FAILED_OUTCOMES = {"failed", "aborted", "interrupted", "timeout", "start_refused", "error"}
#: Frames that are about the queue or the plan, not progress the user sees.
_NOT_PROGRESS = {"run.status", "plan.updated", "checkin.pending"}
_API = "/api/v1"


# --- sign-in ------------------------------------------------------------------


class User:
    """One test user's tokens; renews the access token before it runs out.

    Args:
        entry: One ``users`` entry of the tokens file.
    """

    def __init__(self, entry: dict[str, Any]) -> None:
        self.label = str(entry["label"])
        self._access = str(entry["access_token"])
        self._refresh = entry.get("refresh_token")
        self._expires_at = float(entry.get("expires_at") or 0)
        self._client_id = entry.get("client_id")
        self._region = entry.get("region")
        self._lock = threading.Lock()

    def token(self) -> str:
        """The access token, renewed first when it has under five minutes left."""
        with self._lock:
            if self._refresh and self._expires_at - time.time() < 300:
                self._renew()
            return self._access

    def _renew(self) -> None:
        import boto3
        from botocore import UNSIGNED
        from botocore.config import Config

        client = boto3.client(
            "cognito-idp", region_name=self._region, config=Config(signature_version=UNSIGNED)
        )
        answer = client.initiate_auth(
            AuthFlow="REFRESH_TOKEN_AUTH",
            ClientId=self._client_id,
            AuthParameters={"REFRESH_TOKEN": self._refresh},
        )["AuthenticationResult"]
        self._access = answer["AccessToken"]
        self._expires_at = time.time() + int(answer["ExpiresIn"])


def read_users(path: Path) -> list[User]:
    """Read the tokens file (see ``make_test_users.py``)."""
    users = json.loads(path.read_text(encoding="utf-8"))["users"]
    if not users:
        raise SystemExit(f"{path} holds no users")
    return [User(entry) for entry in users]


# --- one run --------------------------------------------------------------------


@dataclass
class Frame:
    """One event-stream frame and when it arrived (seconds on this machine's clock)."""

    event: str
    data: dict[str, Any]
    received: float


@dataclass
class Row:
    """One CSV row (see the module docstring)."""

    capability: str
    user: str
    task_id: str = ""
    run_id: str = ""
    start_accepted_at: str = ""
    queue_wait_s: float | None = None
    time_to_first_event_s: float | None = None
    wall_time_s: float | None = None
    outcome: str = "error"
    error: str = ""
    resumes: int = 0
    reconnects: int = 0

    def as_csv(self) -> dict[str, Any]:
        """The row as CSV cells, times rounded to milliseconds."""
        cells = {name: getattr(self, name) for name in COLUMNS}
        for name in ("queue_wait_s", "time_to_first_event_s", "wall_time_s"):
            value = cells[name]
            cells[name] = "" if value is None else f"{value:.3f}"
        return cells


def parse_sse(lines: Iterator[str]) -> Iterator[tuple[str | None, str, str]]:
    """Read server-sent events: yields ``(id, event, data)`` for each frame."""
    frame_id: str | None = None
    event = "message"
    data: list[str] = []
    for line in lines:
        if line == "":
            if data:
                yield frame_id, event, "\n".join(data)
            event, data = "message", []
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "id":
            frame_id = value
        elif name == "event":
            event = value
        elif name == "data":
            data.append(value)


class Stream(threading.Thread):
    """Holds one task's event stream open, reopening it from the last frame if it drops.

    Args:
        client: The HTTP client.
        user: Whose token to send.
        task_id: The task.
        on_frame: Called for every frame.
    """

    def __init__(
        self, client: httpx.Client, user: User, task_id: str, on_frame: Callable[[Frame], None]
    ) -> None:
        super().__init__(daemon=True)
        self._client, self._user, self._task_id, self._on_frame = client, user, task_id, on_frame
        self.connected = threading.Event()
        self.stop = threading.Event()
        self.reconnects = 0
        self._last_id: str | None = None

    def run(self) -> None:
        """Read frames until told to stop."""
        while not self.stop.is_set():
            headers = {"Authorization": f"Bearer {self._user.token()}"}
            # The stream route takes its place from `cursor`, as the browser sends it.
            params = {} if self._last_id is None else {"cursor": self._last_id}
            try:
                with self._client.stream(
                    "GET", f"{_API}/tasks/{self._task_id}/events", headers=headers, params=params,
                    timeout=httpx.Timeout(10.0, read=120.0),
                ) as response:
                    response.raise_for_status()
                    self.connected.set()
                    for frame_id, event, data in parse_sse(response.iter_lines()):
                        if frame_id is not None:
                            self._last_id = frame_id
                        try:
                            payload = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        self._on_frame(Frame(event, payload, time.monotonic()))
                        if self.stop.is_set():
                            return
            except httpx.HTTPError:
                pass
            if not self.stop.is_set():
                self.reconnects += 1
                self.stop.wait(1.0)


def _call(
    client: httpx.Client, user: User, method: str, path: str, body: Any = None
) -> httpx.Response:
    return client.request(
        method, f"{_API}{path}", json=body, headers={"Authorization": f"Bearer {user.token()}"}
    )


def _approve_plan(
    client: httpx.Client,
    user: User,
    task_id: str,
    capability: str,
    turn_end: Callable[[str], Frame],
) -> None:
    """Answer the Task Agent until the plan is approved (the stub needs two or three turns).

    The route accepts a turn at once (202); the turn ends later, on the task's event
    stream, as ``agent_turn.completed`` or ``agent_turn.failed``. Each turn is waited
    for before the next is sent, since the route refuses a turn while one is running.

    Raises:
        RuntimeError: A turn failed, or the plan was not approved after 8 turns.
    """
    for turn in range(8):
        plan = _call(client, user, "GET", f"/tasks/{task_id}/plan")
        if plan.status_code == 200 and plan.json().get("status") == "approved":
            return
        message = QUESTIONS[capability] if turn == 0 else "Yes, that is right. Go ahead."
        client_turn_id = str(uuid.uuid4())
        answer = _call(
            client, user, "POST", f"/tasks/{task_id}/task-agent-turns",
            {"message": message, "client_turn_id": client_turn_id},
        )
        answer.raise_for_status()
        ended = turn_end(client_turn_id)
        if ended.event == "agent_turn.failed":
            raise RuntimeError(f"a Task Agent turn failed: {ended.data.get('code')}")
    raise RuntimeError("the plan was not approved after 8 Task Agent turns")


def _finished(capability: str, walks: list[dict[str, Any]], first: str) -> str | None:
    """The run's outcome once its last walk has ended, else ``None``."""
    parentless = [w for w in walks if w.get("parent_capability_run_id") is None]
    for walk in parentless:
        if walk["status"] in TERMINAL - {"succeeded", "degraded"}:
            return str(walk["status"])
    if capability == "options_scoping":
        last = [w for w in parentless if w.get("purpose") == "longlist"]
    elif capability == "theory_of_change":
        last = [w for w in parentless if w.get("toc_walk") == "check"]
    else:
        last = [w for w in parentless if w["capability_run_id"] == first]
    if last and all(w["status"] in TERMINAL for w in last):
        return str(last[0]["status"])
    return None


def _walks(client: httpx.Client, user: User, task_id: str) -> list[dict[str, Any]]:
    response = _call(client, user, "GET", f"/tasks/{task_id}/runs?limit=200")
    response.raise_for_status()
    return list(response.json()["data"])


def one_run(
    client: httpx.Client, user: User, capability: str, *, timeout_s: float
) -> Row:
    """Make one task, start its run and follow it to the end.

    Args:
        client: The HTTP client (its base URL is the address under test).
        user: The test user.
        capability: ``evidence_search``, ``options_scoping`` or ``theory_of_change``.
        timeout_s: Give up on the run after this long.

    Returns:
        The run's row.
    """
    row = Row(capability=capability, user=user.label)
    frames: list[Frame] = []
    changed = threading.Event()
    stream: Stream | None = None

    def on_frame(frame: Frame) -> None:
        frames.append(frame)
        changed.set()

    def turn_end(client_turn_id: str) -> Frame:
        give_up = time.monotonic() + timeout_s
        while time.monotonic() < give_up:
            for frame in list(frames):
                if (
                    frame.event in ("agent_turn.completed", "agent_turn.failed")
                    and frame.data.get("client_turn_id") == client_turn_id
                ):
                    return frame
            changed.wait(timeout=1.0)
            changed.clear()
        raise TimeoutError("a Task Agent turn did not end on the stream")

    try:
        created = _call(
            client, user, "POST", "/tasks",
            {"name": f"Load test {uuid.uuid4().hex[:8]}", "capability": capability},
        )
        created.raise_for_status()
        row.task_id = created.json()["task_id"]
        stream = Stream(client, user, row.task_id, on_frame)
        stream.start()
        stream.connected.wait(30)
        _approve_plan(client, user, row.task_id, capability, turn_end)
        started = _call(client, user, "POST", f"/tasks/{row.task_id}/runs", {})
        accepted = time.monotonic()
        if started.status_code != 201:
            row.outcome = "start_refused"
            row.error = started.text[:200]
            return row
        row.start_accepted_at = datetime.now(UTC).isoformat()
        row.run_id = started.json()["capability_run_id"]
        answered: set[str] = set()
        deadline = accepted + timeout_s
        next_poll = accepted + 30
        # Each frame is looked at once: ``processed`` frames are behind us.
        processed = 0
        ended = False
        while True:
            changed.wait(timeout=1.0)
            changed.clear()
            fresh = frames[processed:]
            processed += len(fresh)
            for frame in fresh:
                check_in = frame.data.get("check_in") or {}
                if (
                    frame.event == "checkin.pending"
                    and check_in.get("kind") == "baseline_confirm"
                    and check_in.get("check_in_id") not in answered
                ):
                    answered.add(check_in["check_in_id"])
                    _call(
                        client, user, "POST",
                        f"/tasks/{row.task_id}/check-ins/{check_in['check_in_id']}/response",
                        {"kind": "option", "option_id": "confirm_plan"},
                    )
                if (
                    row.time_to_first_event_s is None
                    and frame.received >= accepted
                    and _is_progress(frame)
                ):
                    row.time_to_first_event_s = frame.received - accepted
                ended = ended or (
                    frame.event == "run.status" and frame.data.get("status") in TERMINAL
                )
            now = time.monotonic()
            if ended or now >= next_poll:
                next_poll = now + 30
                walks = _walks(client, user, row.task_id)
                outcome = _finished(capability, walks, row.run_id)
                if outcome is not None:
                    row.wall_time_s = time.monotonic() - accepted
                    row.outcome = outcome
                    row.queue_wait_s = _queue_wait(walks, row.run_id)
                    break
            if now >= deadline:
                walks = _walks(client, user, row.task_id)
                row.outcome = "timeout"
                row.queue_wait_s = _queue_wait(walks, row.run_id)
                row.error = "; ".join(_where(w) for w in walks)[:200]
                break
        row.resumes = sum(1 for f in frames if f.event == "run.resumed")
    except Exception as exc:  # noqa: BLE001 - one run's failure is a row, not a crash
        row.outcome = "error"
        row.error = f"{type(exc).__name__}: {exc}"[:200]
    finally:
        if stream is not None:
            stream.stop.set()
            row.reconnects = stream.reconnects
    return row


def _where(walk: dict[str, Any]) -> str:
    """Where one walk stands, for a timed-out row: ``purpose:status@last stage``."""
    stages = walk.get("stages") or [{}]
    return f"{walk.get('purpose') or 'run'}:{walk['status']}@{stages[-1].get('stage')}"


def _is_progress(frame: Frame) -> bool:
    if frame.event in _NOT_PROGRESS:
        return False
    return not (frame.event == "tick" and frame.data.get("heartbeat"))


def _queue_wait(walks: list[dict[str, Any]], run_id: str) -> float | None:
    walk = next((w for w in walks if w["capability_run_id"] == run_id), None)
    if walk is None or not walk.get("first_claimed_at"):
        return None
    claimed = datetime.fromisoformat(walk["first_claimed_at"])
    return (claimed - datetime.fromisoformat(walk["started_at"])).total_seconds()


# --- the load ---------------------------------------------------------------------


def parse_mix(text: str) -> dict[str, int]:
    """``es=80,os=10,toc=10`` to capability weights."""
    mix: dict[str, int] = {}
    for part in text.split(","):
        key, _, weight = part.partition("=")
        if key.strip() not in CAPABILITIES or not weight.strip().isdigit():
            raise argparse.ArgumentTypeError(f"bad mix entry {part!r} (use es=80,os=10,toc=10)")
        mix[CAPABILITIES[key.strip()]] = int(weight)
    if not any(mix.values()):
        raise argparse.ArgumentTypeError("the mix needs at least one weight above 0")
    return mix


def mix_order(mix: dict[str, int]) -> Iterator[str]:
    """Capabilities in the mix's proportions, spread evenly (smooth weighted round robin)."""
    current = dict.fromkeys(mix, 0)
    total = sum(mix.values())
    while True:
        for name, weight in mix.items():
            current[name] += weight
        chosen = max(current, key=lambda name: current[name])
        current[chosen] -= total
        yield chosen


def target_at(elapsed_s: float, args: argparse.Namespace) -> int:
    """How many runs should be in flight ``elapsed_s`` into the step."""
    if args.runs is not None:
        return int(args.runs)
    if args.hold is not None:
        return int(args.hold)
    low, high = args.ramp
    return round(low + (high - low) * min(elapsed_s / (args.minutes * 60), 1.0))


def run_load(args: argparse.Namespace) -> int:
    """Start the runs, write the CSV, and print the steady check when asked."""
    users = read_users(args.tokens)
    order = mix_order(args.mix)
    lock = threading.Lock()
    in_flight: list[threading.Thread] = []
    counter = 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with (
        httpx.Client(base_url=args.base_url, timeout=60.0) as client,
        args.out.open("w", newline="", encoding="utf-8") as handle,
    ):
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()

        def work(user: User, capability: str) -> None:
            row = one_run(client, user, capability, timeout_s=args.run_timeout_minutes * 60)
            with lock:
                writer.writerow(row.as_csv())
                handle.flush()
            print(f"{row.capability} {row.outcome} wall={row.as_csv()['wall_time_s']}s", flush=True)

        began = time.monotonic()
        while True:
            elapsed = time.monotonic() - began
            target = target_at(elapsed, args)
            in_flight = [thread for thread in in_flight if thread.is_alive()]
            over = counter > 0 if args.runs is not None else elapsed >= args.minutes * 60
            if over:
                break
            while len(in_flight) < target:
                thread = threading.Thread(
                    target=work, args=(users[counter % len(users)], next(order)), daemon=True
                )
                thread.start()
                in_flight.append(thread)
                counter += 1
            time.sleep(0.5)
        for thread in in_flight:
            thread.join()
    print(f"{counter} runs written to {args.out}")
    if args.previous is not None:
        return print_steady(args.out, args.previous, window_s=args.window_minutes * 60)
    return 0


# --- the steady check ---------------------------------------------------------


def read_rows(path: Path) -> list[dict[str, str]]:
    """Read a CSV written by this script."""
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def p95(values: Sequence[float]) -> float | None:
    """The 95th percentile, with straight lines between ranks; ``None`` under two values."""
    if len(values) < 2:
        return None
    return statistics.quantiles(values, n=20, method="inclusive")[18]


def last_window(rows: list[dict[str, str]], window_s: float) -> list[dict[str, str]]:
    """The rows whose run started in the last ``window_s`` before the step's last start.

    A run Start refused has no start time and is kept: it belongs to the step's end.
    """
    starts = [
        datetime.fromisoformat(r["start_accepted_at"]) for r in rows if r["start_accepted_at"]
    ]
    if not starts:
        return rows
    since = max(starts).timestamp() - window_s
    return [
        r for r in rows
        if not r["start_accepted_at"]
        or datetime.fromisoformat(r["start_accepted_at"]).timestamp() >= since
    ]


@dataclass
class Check:
    """One line of the steady check."""

    name: str
    current: float | None
    previous: float | None
    ok: bool
    note: str = field(default="")


def steady_checks(
    current: list[dict[str, str]], previous: list[dict[str, str]], *, window_s: float = 600
) -> list[Check]:
    """The contract's "steady" test for a load step against the step before.

    Over the last ``window_s`` of each step: the 95th percentile of queue wait and
    of time to first event are each within 20% of the step before, and under 1% of
    runs failed.

    Args:
        current: This step's rows.
        previous: The step before's rows.
        window_s: The window (10 minutes).

    Returns:
        The three checks.
    """
    now, before = last_window(current, window_s), last_window(previous, window_s)
    checks = []
    for column in ("queue_wait_s", "time_to_first_event_s"):
        cur = p95([float(r[column]) for r in now if r[column]])
        prev = p95([float(r[column]) for r in before if r[column]])
        ok = cur is not None and prev is not None and abs(cur - prev) <= 0.2 * prev
        checks.append(Check(f"p95 {column}", cur, prev, ok))
    failed = sum(1 for r in now if r["outcome"] in FAILED_OUTCOMES)
    share = failed / len(now) if now else None
    checks.append(
        Check("share of runs failed", share, None, share is not None and share < 0.01,
              f"{failed} of {len(now)}")
    )
    return checks


def print_steady(current: Path, previous: Path, *, window_s: float = 600) -> int:
    """Print the steady check; exit status 0 when steady, 1 when not."""
    checks = steady_checks(read_rows(current), read_rows(previous), window_s=window_s)
    for check in checks:
        pairs = (("now", check.current), ("before", check.previous))
        values = " ".join(f"{label}={value:.3f}" for label, value in pairs if value is not None)
        print(f"{'ok  ' if check.ok else 'NOT '} {check.name}: {values} {check.note}".rstrip())
    steady = all(check.ok for check in checks)
    print("steady" if steady else "not steady")
    return 0 if steady else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Parse the command line and run."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="start runs and write one CSV row for each")
    run.add_argument("--base-url", required=True, help="the API address, e.g. https://api.<domain>")
    run.add_argument("--tokens", type=Path, required=True, help="the file make_test_users.py wrote")
    run.add_argument("--out", type=Path, required=True, help="the CSV to write")
    run.add_argument("--mix", type=parse_mix, default=parse_mix("es=80,os=10,toc=10"))
    load = run.add_mutually_exclusive_group(required=True)
    load.add_argument("--runs", type=int, help="start N runs at once")
    load.add_argument("--hold", type=int, help="keep N runs going for --minutes")
    load.add_argument("--ramp", type=int, nargs=2, metavar=("A", "B"), help="go from A to B runs")
    run.add_argument("--minutes", type=float, help="how long --hold or --ramp lasts")
    run.add_argument("--run-timeout-minutes", type=float, default=90.0)
    run.add_argument("--previous", type=Path, help="the step before's CSV: print the steady check")
    run.add_argument("--window-minutes", type=float, default=10.0)
    steady = commands.add_parser("steady", help="the steady check for two CSV files")
    steady.add_argument("current", type=Path)
    steady.add_argument("previous", type=Path)
    steady.add_argument("--window-minutes", type=float, default=10.0)
    args = parser.parse_args(argv)
    if args.command == "steady":
        return print_steady(args.current, args.previous, window_s=args.window_minutes * 60)
    if args.runs is None and not args.minutes:
        parser.error("--hold and --ramp need --minutes")
    return run_load(args)


if __name__ == "__main__":
    sys.exit(main())
