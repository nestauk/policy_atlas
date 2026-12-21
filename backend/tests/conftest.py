"""Test fixtures.

The `conn` fixture runs the real Alembic migration once per session, then gives
each test a connection inside a transaction that rolls back — clean isolation
without re-migrating on every test.
"""

import functools
import hashlib
import itertools
import os
import threading
import zlib
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, Engine

load_dotenv()

# The suite is zero-egress by policy (socket-deny) and every live/stub switch
# keys off these variables — a developer's real backend/.env must never flip
# a test onto a live code path (task 025 live-check finding: the CLI pin
# test drove `agent.main` straight into the OpenAI branch). Scrub the
# product-egress keys the .env may carry; DATABASE_URL and friends survive.
for _egress_key in (
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "AWS_BEARER_TOKEN_BEDROCK",
    "POLICY_ATLAS_BEDROCK_KEY_SOURCE",
    "POLICY_ATLAS_MODEL_ROUTE",
    "POLICY_ATLAS_MODEL_ROUTE_FILE",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "LANGFUSE_HOST",
    "LANGFUSE_BASE_URL",
    "POSTHOG_PROJECT_TOKEN",
    "POSTHOG_HOST",
    "OVERTON_API_KEY",
    "OPENALEX_API_KEY",
):
    os.environ.pop(_egress_key, None)

# boto3 resolves credentials when a client is built. With none configured (CI), the
# chain ends by asking the EC2 instance-metadata address, which socket-deny turns
# into an HTTPClientError at construction (task 053 CI failure). A developer's
# machine has ~/.aws credentials, so the probe never ran locally. Disable it: the
# Cohere and Claude clients are then built with no credentials, which only matters
# at request time, and the suite never sends one.
os.environ["AWS_EC2_METADATA_DISABLED"] = "true"

# Fixture corpus moved out of the package (contract decision 12, task 016) — point
# FixtureFetcher's default resolution at the repo test-data home for the suite.
os.environ.setdefault("POLICY_ATLAS_FIXTURE_CORPUS", str(Path(__file__).parent / "data"))

# One test database per pytest-xdist worker. `make test` runs the suite on every core;
# the workers would otherwise share one Postgres database and trip over each other's
# rows. Each worker takes the database named in DATABASE_URL, appends its worker id and
# process id (``policy_atlas_test_gw3_8123``) and rewrites DATABASE_URL for its own
# process, so every later reader of the variable (the engine fixture, the migration and
# API tests) sees the worker's copy. The copies are dropped when the worker finishes.
#
# Running all migrations takes seconds, so they do not run once per worker: the first
# worker to arrive migrates a template database (``policy_atlas_test_template``), and
# every worker's database is then made as a copy of it (``CREATE DATABASE ... TEMPLATE``,
# a copy made inside Postgres in well under a second). The template carries a
# fingerprint of the migration files as its comment; when a migration file changes, the
# next run sees a different fingerprint and builds the template again, so it never goes
# stale. `make reset-test-db` drops it, so `make test` migrates exactly once per run. No
# test connects to the template, so it never holds rows. A run without xdist
# (``-p no:xdist``, or ``-n 0``) has no worker id and keeps the plain database.
_WORKER = os.environ.get("PYTEST_XDIST_WORKER")
#: Key of the database lock the workers take in turn to build and copy the template.
_TEMPLATE_LOCK_KEY = 740_740_002
if _WORKER and os.environ.get("DATABASE_URL"):
    import atexit

    import psycopg
    from psycopg import sql

    _base_url = os.environ["DATABASE_URL"]
    _head, _name = _base_url.rstrip("/").rsplit("/", 1)
    _name, _, _query = _name.partition("?")
    if not _name.lower().endswith("_test"):
        raise RuntimeError(f"refusing to copy a test database not named *_test: {_name!r}")
    # The process id keeps two suites running at once on one Postgres apart (their
    # workers share the names gw0, gw1, ...).
    _worker_name = f"{_name}_{_WORKER}_{os.getpid()}"
    _template_name = f"{_name}_template"
    _fingerprint = hashlib.sha256()
    for _file in sorted(Path("alembic").rglob("*.py")) + [Path("alembic.ini")]:
        _fingerprint.update(_file.as_posix().encode() + b"\0" + _file.read_bytes())
    _built_from = _fingerprint.hexdigest()
    _suffix = f"?{_query}" if _query else ""
    # psycopg wants the plain scheme, not SQLAlchemy's "postgresql+psycopg".
    _base_dsn = _base_url.replace("postgresql+psycopg://", "postgresql://", 1)
    _plain_head = _head.replace("postgresql+psycopg://", "postgresql://", 1)
    # The base database already exists (make reset-test-db); connect to it in
    # autocommit mode, because CREATE DATABASE cannot run inside a transaction.
    with psycopg.connect(_base_dsn, autocommit=True) as _c:
        _c.execute("SELECT pg_advisory_lock(%s)", (_TEMPLATE_LOCK_KEY,))
        try:
            _built_for = _c.execute(
                "SELECT shobj_description(oid, 'pg_database') FROM pg_database"
                " WHERE datname = %s",
                (_template_name,),
            ).fetchone()
            if _built_for is None or _built_for[0] != _built_from:
                _c.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                        sql.Identifier(_template_name)
                    )
                )
                _c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(_template_name)))
                # The chunk-retrieval query needs the pgvector extension in every
                # database the tests use. The compose user is a superuser.
                with psycopg.connect(f"{_plain_head}/{_template_name}", autocommit=True) as _t:
                    _t.execute("CREATE EXTENSION IF NOT EXISTS vector")
                # The migration reads DATABASE_URL (alembic/env.py); it connects
                # without a pool, so no connection to the template is left open.
                os.environ["DATABASE_URL"] = f"{_head}/{_template_name}{_suffix}"
                command.upgrade(AlembicConfig("alembic.ini"), "head")
                _c.execute(
                    sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                        sql.Identifier(_template_name), sql.Literal(_built_from)
                    )
                )
            _c.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(_worker_name)
                )
            )
            _c.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                    sql.Identifier(_worker_name), sql.Identifier(_template_name)
                )
            )
        finally:
            _c.execute("SELECT pg_advisory_unlock(%s)", (_TEMPLATE_LOCK_KEY,))
    os.environ["DATABASE_URL"] = f"{_head}/{_worker_name}{_suffix}"

    def _drop_worker_db() -> None:
        try:
            with psycopg.connect(_base_dsn, autocommit=True) as c:
                c.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                        sql.Identifier(_worker_name)
                    )
                )
        except Exception:  # noqa: BLE001 - best effort at interpreter exit
            pass

    atexit.register(_drop_worker_db)


def _alembic_cfg() -> AlembicConfig:
    cfg = AlembicConfig("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", _db_url())
    return cfg


DEV_DB_NAME = "policy_atlas"  # the dev database; tests must not run here (they commit)


def _db_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.fail(
            "DATABASE_URL is not set. Run 'make setup', then 'make test' "
            "(it targets the policy_atlas_test database)."
        )
    # Match is intentionally host-agnostic and name-based: block the dev DB name on any host.
    # (A differently-named prod/Aurora DB is out of scope — make test never targets it.)
    db_name = url.rstrip("/").rsplit("/", 1)[-1].split("?")[0].lower()
    if db_name == DEV_DB_NAME:
        pytest.fail(
            f"Refusing to run tests against the dev database {DEV_DB_NAME!r} — tests commit and "
            "would pollute it. Use 'make test' (targets policy_atlas_test), or point DATABASE_URL "
            "at a disposable *_test database."
        )
    return url


@pytest.fixture(scope="session", autouse=True)
def _migrated_database() -> None:
    """Bring the worker's database to the current schema before any test.

    Tests that build their own client (``api_client``) never ask for the
    ``engine`` fixture, so they used to depend on an earlier test in the same
    worker having run the migrations: whichever test landed first on a fresh
    worker failed with a missing table. Task 058 added enough tests to change
    the order and expose it; the migration now runs once per worker, first.
    """
    # Idempotent: alembic checks the current head.
    command.upgrade(_alembic_cfg(), "head")


class _ReusedKeys:
    """The development issuer's ``rsa`` module, with keys made once per test process.

    Making a 2048-bit RSA key takes about a tenth of a second, and nearly every API
    test makes one for its throwaway issuer. Here the issuer takes its keys in turn
    from a pool of distinct keys, each made once, the first time it is asked for: two
    issuers in one test still sign with different keys, so a token signed by the other
    issuer is still refused.
    """

    def __init__(self, size: int = 16) -> None:
        from cryptography.hazmat.primitives.asymmetric import rsa

        self._rsa = rsa
        self._size = size
        self._pool: list[Any] = []
        self._turn = itertools.count()
        self._lock = threading.Lock()

    def generate_private_key(self, public_exponent: int, key_size: int) -> Any:
        assert (public_exponent, key_size) == (65537, 2048)
        # Each key is made the first time its turn comes, so a run that makes no
        # issuer makes no key.
        with self._lock:
            turn = next(self._turn) % self._size
            if turn == len(self._pool):
                self._pool.append(
                    self._rsa.generate_private_key(public_exponent=65537, key_size=2048)
                )
            return self._pool[turn]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._rsa, name)


class _ReadKeys:
    """The development issuer's ``serialization`` module, reading each key file's bytes once.

    Reading a PEM private key checks the key, which takes about a tenth of a second;
    every token a test mints reads its issuer's key again.
    """

    def __init__(self) -> None:
        from cryptography.hazmat.primitives import serialization

        self._serialization = serialization
        self.load_pem_private_key = functools.lru_cache(maxsize=64)(
            serialization.load_pem_private_key
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._serialization, name)


@pytest.fixture(scope="session", autouse=True)
def _quick_issuer_keys() -> Generator[None, None, None]:
    """Let every test's throwaway issuer reuse keys made once per test process."""
    from policy_atlas.api import dev_issuer

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(dev_issuer, "rsa", _ReusedKeys())
        patch.setattr(dev_issuer, "serialization", _ReadKeys())
        yield


@pytest.fixture(scope="session")
def engine(_migrated_database: None) -> Generator[Engine, None, None]:
    e = create_engine(_db_url())
    yield e
    e.dispose()


@pytest.fixture
def conn(engine: Engine) -> Generator[Connection, None, None]:
    with engine.connect() as connection:
        trans = connection.begin()
        try:
            yield connection
        finally:
            trans.rollback()


@pytest.fixture(autouse=True)
def _empty_search_cache() -> Generator[None, None, None]:
    """Start every test with an empty provider-response cache.

    The live transport caches responses in a module-level store keyed by URL
    and parameters (the key never carries the API key), with a one-hour life.
    Two tests that build a live backend around a scripted fetch and ask for
    the same page share that store, so one test's reply answered the other's
    request (found at the task 051 review, 2026-10-09: an Overton page-2 reply
    without a next page cut a later test's search to two pages).
    """
    from policy_atlas.evidence_search.sourcing import search_live

    with search_live._SEARCH_CACHE_LOCK:
        search_live._SEARCH_CACHE.clear()
    yield


def in_part(test_id: str, part: str) -> bool:
    """Whether a test belongs to one part of the suite, for a run split over machines.

    Args:
        test_id: The test's id (``tests/api/test_x.py::test_y[case]``).
        part: ``"<number>/<total>"``, numbered from 1 (``"2/4"``: the second of four).

    Returns:
        True for exactly one ``number`` of each ``total``: every test runs in one part.
    """
    number, total = (int(piece) for piece in part.split("/"))
    return zlib.crc32(test_id.encode()) % total == number - 1


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Keep only this machine's part of the suite when ``TEST_PART`` is set (CI sets it)."""
    part = os.environ.get("TEST_PART")
    if not part:
        return
    dropped = [item for item in items if not in_part(item.nodeid, part)]
    items[:] = [item for item in items if in_part(item.nodeid, part)]
    config.hook.pytest_deselected(items=dropped)
