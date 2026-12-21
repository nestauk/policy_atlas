"""The load-test scripts: a run's row, the steady check, the removal's steps and the refusals."""

from __future__ import annotations

import contextlib
import csv
import importlib.util
import json
import os
import socket
import stat
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest
import uvicorn
from sqlalchemy import update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from policy_atlas.api.app import create_app
from policy_atlas.api.dev_issuer import init, mint_token
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import FEATURE_KEYS, capability_run
from tests.helpers import delete_task_data, now

_LOAD = Path(__file__).resolve().parents[3] / "scripts" / "load"


def _load(name: str) -> ModuleType:
    sys.path.insert(0, str(_LOAD))
    spec = importlib.util.spec_from_file_location(name, _LOAD / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


run_load = _load("run_load")
guards = _load("guards")
remove_copy = _load("remove_copy")
seed_copy = _load("seed_copy")
make_test_users = _load("make_test_users")


# --- a run's row, against the app in stub mode on a local server ----------------


@pytest.fixture
def stub_server(
    tmp_path: Path, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[str, str]]:
    """The API with load-test stubs (short waits, a small corpus) on a free local port."""
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"calls": {"*": {"duration_s": [[0, 0.01], [1, 0.02]]}}}))
    monkeypatch.setenv("STUB_PROFILE", str(profile))
    monkeypatch.setenv("STUB_DOCUMENT_COUNT", "4")
    # Other tests' waiting runs set aside, so this server's worker takes only ours.
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.status.in_(("queued", "running")))
            .values(status="interrupted", ended_at=now())
        )
    key_dir = tmp_path / "issuer"
    settings = Settings(
        "http://dev-issuer.local", "load-script-test", None, init(key_dir),
        "http://app.example.test", os.environ["DATABASE_URL"],
        features_on=frozenset(FEATURE_KEYS),
        worker_loop=True,  # the server's worker takes runs on its own, as a deployed one does
    )
    user = f"load-user-{uuid.uuid4()}"
    # An hour: a loaded machine can take many minutes over one stub run.
    token = mint_token(user, settings.oidc_issuer, settings.oidc_client_id, 3600, key_dir)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings=settings), host="127.0.0.1", port=port, log_level="error"
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}", token
    finally:
        server.should_exit = True
        thread.join(timeout=30)


@pytest.mark.slow
def test_a_run_s_row_has_its_queue_wait_first_event_wall_time_and_outcome(
    stub_server: tuple[str, str], engine: Engine
) -> None:
    base_url, token = stub_server
    user = run_load.User({"label": "load-user-001", "access_token": token})

    import httpx

    with httpx.Client(base_url=base_url, timeout=60.0) as client:
        row = run_load.one_run(client, user, "evidence_search", timeout_s=600)
    try:
        assert row.outcome == "succeeded", row.error
        assert row.queue_wait_s is not None and 0 <= row.queue_wait_s < 60
        assert row.time_to_first_event_s is not None and row.time_to_first_event_s >= 0
        assert row.wall_time_s is not None and row.wall_time_s >= row.time_to_first_event_s
        assert row.start_accepted_at and row.run_id and row.resumes == 0
    finally:
        # The stored documents are shared (keyed by their bytes): one that another
        # task's report still cites stays, with this task's own rows.
        with contextlib.suppress(IntegrityError), engine.begin() as conn:
            delete_task_data(conn, uuid.UUID(row.task_id))


def test_a_run_s_outcome_and_queue_wait_are_read_from_its_own_walk() -> None:
    walks = [
        {
            "capability_run_id": "mine",
            "parent_capability_run_id": None,
            "status": "succeeded",
            "started_at": "2026-12-01T10:00:00+00:00",
            "first_claimed_at": "2026-12-01T10:00:02.500000+00:00",
        },
        {
            "capability_run_id": "waiting",
            "parent_capability_run_id": None,
            "status": "queued",
            "started_at": "2026-12-01T10:00:01+00:00",
            "first_claimed_at": None,
        },
    ]
    assert run_load._finished("evidence_search", walks, "mine") == "succeeded"
    assert run_load._finished("evidence_search", walks, "waiting") is None
    assert run_load._queue_wait(walks, "mine") == 2.5
    assert run_load._queue_wait(walks, "waiting") is None


def test_an_interrupted_run_ends_the_wait_and_counts_as_failed() -> None:
    walks = [
        {"capability_run_id": "mine", "parent_capability_run_id": None, "status": "interrupted"}
    ]
    assert run_load._finished("evidence_search", walks, "mine") == "interrupted"
    assert "interrupted" in run_load.FAILED_OUTCOMES


# --- the steady check -----------------------------------------------------------


def _write(path: Path, rows: list[tuple[str, float, float, str]]) -> Path:
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=run_load.COLUMNS)
        writer.writeheader()
        for start, wait, first, outcome in rows:
            writer.writerow(
                dict.fromkeys(run_load.COLUMNS, "")
                | {"start_accepted_at": start, "queue_wait_s": wait,
                   "time_to_first_event_s": first, "outcome": outcome}
            )
    return path


def _step(
    minute0: int, waits: list[float], firsts: list[float], outcomes: list[str]
) -> list[tuple[str, float, float, str]]:
    return [
        (f"2026-12-01T10:{minute0 + i:02d}:00+00:00", w, f, o)
        for i, (w, f, o) in enumerate(zip(waits, firsts, outcomes, strict=True))
    ]


def test_the_steady_check_compares_the_last_ten_minutes_with_the_step_before(
    tmp_path: Path,
) -> None:
    # Before: 0..10 s. Now: an early slow run outside the window, then 0..11 s.
    ten = [float(i) for i in range(11)]
    before = _write(tmp_path / "a.csv", _step(0, ten, ten, ["succeeded"] * 11))
    now = _write(
        tmp_path / "b.csv",
        _step(0, [500.0], [500.0], ["failed"])
        + _step(11, [i * 1.1 for i in range(11)], [i * 1.1 for i in range(11)], ["succeeded"] * 11),
    )

    checks = run_load.steady_checks(run_load.read_rows(now), run_load.read_rows(before))

    wait, first, failed = checks
    # p95 of 0..10 with straight lines between ranks is 9.5; of 0, 1.1, ..., 11 it is 10.45.
    assert wait.previous == pytest.approx(9.5) and wait.current == pytest.approx(10.45)
    assert wait.ok and first.ok
    assert failed.current == 0 and failed.ok
    assert run_load.print_steady(now, before) == 0


def test_a_step_with_a_slower_queue_or_one_failure_in_fifty_is_not_steady(tmp_path: Path) -> None:
    ten = [float(i) for i in range(11)]
    before = _write(tmp_path / "a.csv", _step(0, ten, ten, ["succeeded"] * 11))
    slower = _write(
        tmp_path / "b.csv", _step(0, [i * 1.3 for i in range(11)], ten, ["succeeded"] * 11)
    )
    outcomes = ["succeeded"] * 49 + ["timeout"]
    failing = _write(
        tmp_path / "c.csv",
        [(f"2026-12-01T10:00:{i:02d}+00:00", 5.0, 5.0, o) for i, o in enumerate(outcomes)],
    )

    slow_checks = run_load.steady_checks(run_load.read_rows(slower), run_load.read_rows(before))
    fail_checks = run_load.steady_checks(run_load.read_rows(failing), run_load.read_rows(failing))

    assert not slow_checks[0].ok and slow_checks[1].ok
    assert fail_checks[2].current == pytest.approx(0.02) and not fail_checks[2].ok


# --- the removal ------------------------------------------------------------------


def _config(tmp_path: Path, prefix: str) -> Path:
    path = tmp_path / "pa_config.json"
    path.write_text(json.dumps({
        "load": {
            "aws_region": "eu-west-2", "name_prefix": prefix,
            "policy_atlas_config": {"backend": {"upload_bucket_name": f"{prefix}-pa-uploads"}},
        },
        "staging": {
            "aws_region": "eu-west-2", "name_prefix": "",
            "policy_atlas_config": {"backend": {"upload_bucket_name": "pa-staging-uploads"}},
        },
    }))
    return path


def test_the_removal_runs_its_steps_in_order_with_names_from_the_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = tmp_path / "calls.log"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool, answer in (("aws", "found-1"), ("npx", "")):
        script = bin_dir / tool
        script.write_text(f'#!/bin/sh\necho "{tool} $*" >> {calls}\necho {answer}\n')
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")

    status = remove_copy.main(
        ["--env-name", "load", "--prefix", "load", "--config", str(_config(tmp_path, "load")),
         "--documents-bucket", "load-stub-docs", "--apply"]
    )

    lines = calls.read_text().splitlines()
    assert status == 0
    destroyed = [line.split()[-1] for line in lines if " destroy " in line]
    assert destroyed == [
        "load-PaV3MigrateStack", "load-PaV3AppStack", "load-PaV3DatabaseStack",
        "load-PaV3CertStack", "load-PaV3NetworkStack",
    ]
    order = [
        next(i for i, line in enumerate(lines) if needle in line)
        for needle in (
            "ssm get-parameter --name /load/policy_atlas_v3/auth/user_pool_id",
            "modify-db-cluster --db-cluster-identifier load-policy-atlas-v3-db-cluster",
            "destroy", "delete-user-pool --user-pool-id found-1",
            "s3 rb s3://load-pa-uploads --force", "s3 rb s3://load-stub-docs --force",
            "delete-db-cluster-snapshot --db-cluster-snapshot-identifier found-1",
            "delete-log-group --log-group-name found-1", "ssm delete-parameter --name found-1",
        )
    ]
    assert order == sorted(order)
    assert all("staging" not in line and "pa-staging-uploads" not in line for line in lines)


# --- the refusals -----------------------------------------------------------------


def test_the_removal_refuses_an_empty_prefix_or_an_environment_of_another_prefix(
    tmp_path: Path,
) -> None:
    config = json.loads(_config(tmp_path, "load").read_text())

    with pytest.raises(guards.Refused, match="empty prefix"):
        remove_copy.steps(env_name="staging", prefix="", config=config)
    with pytest.raises(guards.Refused, match="name_prefix"):
        remove_copy.steps(env_name="staging", prefix="load", config=config)
    with pytest.raises(guards.Refused, match="does not carry the prefix"):
        remove_copy.steps(env_name="load", prefix="load", config=config, documents_bucket="docs")


def test_the_seed_refuses_a_database_without_the_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/policy_atlas_db")

    with pytest.raises(guards.Refused, match="does not carry the prefix"):
        seed_copy.main(["--prefix", "load", "--counts", "unused.json"])
    with pytest.raises(guards.Refused, match="empty prefix"):
        seed_copy.main(["--prefix", "", "--counts", "unused.json"])


def test_the_database_guard_takes_only_the_copy_s_cluster() -> None:
    real = "postgresql+psycopg://u:p@policy-atlas-v3-db-cluster.cluster-x.eu-west-2.rds.amazonaws.com/policy_atlas_db"
    copy = "postgresql+psycopg://u:p@load-policy-atlas-v3-db-cluster.cluster-x.eu-west-2.rds.amazonaws.com/policy_atlas_db"
    guards.check_database(copy, "load")
    with pytest.raises(guards.Refused, match="does not carry the prefix"):
        guards.check_database("postgresql+psycopg://u:p@load-other.example/policy_atlas_db", "load")
    # The first word of the real names is never a copy's prefix.
    with pytest.raises(guards.Refused, match="begin with"):
        guards.check_database(real, "policy")


def test_through_a_tunnel_the_guard_asks_the_server_which_instance_it_is() -> None:
    tunnel = "postgresql+psycopg://u:p@localhost:15432/policy_atlas_db"
    asked: list[str] = []

    def instance(name: str) -> Callable[[str], str]:
        def ask(url: str) -> str:
            asked.append(url)
            return name

        return ask

    guards.check_database(tunnel, "load", instance_of=instance("load-policy-atlas-v3-db-writer"))
    assert asked == [tunnel]
    with pytest.raises(guards.Refused, match="does not carry the prefix"):
        guards.check_database(tunnel, "load", instance_of=instance("policy-atlas-v3-db-writer"))

    def not_aurora(url: str) -> str:
        raise RuntimeError("function aurora_db_instance_identifier() does not exist")

    with pytest.raises(guards.Refused, match="does not carry the prefix"):
        guards.check_database(tunnel, "load", instance_of=not_aurora)


def test_the_user_script_refuses_without_the_prefix_and_never_writes_tokens_in_the_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@db.internal:5432/policy_atlas_db")
    out = ["--out", str(tmp_path / "tokens.json"), "--dev-issuer", str(tmp_path)]

    with pytest.raises(guards.Refused, match="empty prefix"):
        make_test_users.main(["--prefix", "", "--count", "1", *out])
    with pytest.raises(guards.Refused, match="does not carry the prefix"):
        make_test_users.main(["--prefix", "load", "--count", "1", *out])
    with pytest.raises(guards.Refused, match="inside the repository"):
        make_test_users.main(
            ["--prefix", "load", "--count", "1", "--out", str(_LOAD / "tokens.json")]
        )


def test_the_user_script_refuses_a_pool_that_is_not_the_copy_s_own() -> None:
    class Ssm:
        class exceptions:  # noqa: N801 - the shape of a boto3 client
            ParameterNotFound = KeyError

        def get_parameter(self, Name: str) -> dict[str, dict[str, str]]:  # noqa: N803 - boto3's argument name
            return {"Parameter": {"Value": {"user_pool_id": "eu-west-2_COPY"}.get(
                Name.rsplit("/", 1)[-1], "client")}}

    with pytest.raises(guards.Refused, match="not the copy's pool"):
        make_test_users.check_pool(Ssm(), prefix="load", pool_id="eu-west-2_STAGING")
    assert make_test_users.check_pool(Ssm(), prefix="load", pool_id="eu-west-2_COPY") == "client"


def test_a_ramp_goes_from_a_to_b_and_the_mix_keeps_its_shares() -> None:
    import argparse
    import itertools

    ramp = argparse.Namespace(runs=None, hold=None, ramp=(5, 15), minutes=10)
    mix = run_load.parse_mix("es=80,os=10,toc=10")

    targets = [run_load.target_at(minute * 60, ramp) for minute in (0, 5, 10, 12)]
    first_ten = list(itertools.islice(run_load.mix_order(mix), 10))

    assert targets == [5, 10, 15, 15]
    assert sorted(first_ten) == ["evidence_search"] * 8 + ["options_scoping", "theory_of_change"]


@pytest.mark.slow
def test_a_dropped_stream_is_reopened_from_the_last_frame_it_read() -> None:
    import httpx

    asked: list[str | None] = []
    done = threading.Event()

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params.get("cursor"))
        if len(asked) > 1:
            done.set()
        body = 'id: 7\nevent: run.status\ndata: {"status": "running"}\n\n'
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    class _User:
        def token(self) -> str:
            return "t"

    with httpx.Client(transport=httpx.MockTransport(answer), base_url="http://load.test") as client:
        stream = run_load.Stream(client, _User(), "task-1", lambda frame: None)
        stream.start()
        assert done.wait(10)
        stream.stop.set()
        stream.join(10)
    assert asked[:2] == [None, "7"]
