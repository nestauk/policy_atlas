"""Conformance sweep over the as-built `/api/v1` surface.

Table-driven checks against `docs/specs/system/web-api.md` § Error envelope
and § Pagination: the pagination envelope shape and cap, every error-envelope
code class reachable from real routes, OpenAPI naming hygiene (plural/lower
segments, snake_case properties, no leaked internal names), and a
`response_model` whitelist spot check guarding against ORM leakage.
"""

from __future__ import annotations

import re
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute
from sqlalchemy.engine import Engine

from policy_atlas.api.app import create_app
from policy_atlas.api.contract import LIST_PAGE_SIZE_DEFAULT, TaskOut
from policy_atlas.api.dev_issuer import init
from policy_atlas.api.export_openapi import build_openapi_schema
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import capability_run, evidence_scope
from tests.api.resource_support import api_client, create_task


@pytest.fixture(autouse=True)
def _migrated(engine: Engine) -> None:
    """Run the migrations on this worker's database before any request hits it.

    Each pytest worker gets its own empty database (task 056); only the ``engine``
    fixture migrates it, so a test that skips it would hit missing tables.
    """
    del engine

# Routes that intentionally sit outside the bearer-token boundary: process
# liveness/readiness probes, checked before any agent or auth I/O.
# `/api/v1/waitlist` is the splash-page Request-access intake — the first
# intentional public write. The unsubscribe and resubscribe links in an email
# are keyed by the person's token, not by a sign-in. Health probes sit
# outside `/api/v1`.
_UNAUTHENTICATED_ALLOWLIST = frozenset(
    {
        "/healthz",
        "/readyz",
        "/api/v1/waitlist",
        "/api/v1/unsubscribe",
        "/api/v1/resubscribe",
    }
)

# These GET routes are conditionally public: absent Authorization gets an
# indistinguishable 404 unless the requested active task has is_public.
_CONDITIONALLY_PUBLIC_GETS = frozenset(
    {
        "/api/v1/tasks/{task_id}",
        "/api/v1/tasks/{task_id}/funnel",
        "/api/v1/tasks/{task_id}/landscape",
        "/api/v1/tasks/{task_id}/groups",
        "/api/v1/tasks/{task_id}/evidence",
        "/api/v1/tasks/{task_id}/findings",
        "/api/v1/tasks/{task_id}/sources/{source_id}",
        "/api/v1/tasks/{task_id}/artefact",
        "/api/v1/tasks/{task_id}/coverage",
        "/api/v1/tasks/{task_id}/citations/{citation_key}/context",
        "/api/v1/tasks/{task_id}/chunks/{chunk_id}/context",
        # Task 045 (S12): the longlist and the option card, public like the artefact.
        "/api/v1/tasks/{task_id}/longlist",
        "/api/v1/tasks/{task_id}/options/{option_id}",
        # Task 058 (N22): the option rows while the longlist is built, public
        # like the longlist; an empty list (200) before any option exists.
        "/api/v1/tasks/{task_id}/options",
        # Task 046, amendment 3 (R67): the dossier's records, public like the dossier.
        "/api/v1/tasks/{task_id}/sources/{source_id}/records",
        # The baseline's measures, drivers and powers, public like the longlist.
        "/api/v1/tasks/{task_id}/baseline",
        # An option's assessment, public like the option card.
        "/api/v1/tasks/{task_id}/options/{option_id}/assessment",
        # The report over the assessed options, public like the longlist; 200
        # with no report and the reason when there is none.
        "/api/v1/tasks/{task_id}/report",
        # Task 054 (S14, C17): the theory of change, public like the Result tab.
        "/api/v1/tasks/{task_id}/toc",
        "/api/v1/tasks/{task_id}/toc/evidence",
        "/api/v1/tasks/{task_id}/toc/evidence/{evidence_id}/context",
    }
)

# The public routes that must 200 on an empty public task. Derived by
# subtracting the detail routes that legitimately 404 while their derived
# data is absent, so a route added to the surface lands here by default.
_PUBLIC_STRUCTURAL_GETS = _CONDITIONALLY_PUBLIC_GETS - frozenset(
    {
        "/api/v1/tasks/{task_id}/sources/{source_id}",
        "/api/v1/tasks/{task_id}/artefact",
        "/api/v1/tasks/{task_id}/coverage",
        "/api/v1/tasks/{task_id}/citations/{citation_key}/context",
        "/api/v1/tasks/{task_id}/chunks/{chunk_id}/context",
        "/api/v1/tasks/{task_id}/longlist",
        "/api/v1/tasks/{task_id}/options/{option_id}",
        # 404 before the option has an assessment.
        "/api/v1/tasks/{task_id}/options/{option_id}/assessment",
        # 404 before the task has a baseline.
        "/api/v1/tasks/{task_id}/baseline",
        # 404 ``toc_not_found`` on a task that is not a theory of change.
        "/api/v1/tasks/{task_id}/toc",
        "/api/v1/tasks/{task_id}/toc/evidence",
        "/api/v1/tasks/{task_id}/toc/evidence/{evidence_id}/context",
    }
)

# --- Pagination conformance --------------------------------------------------


def test_pagination_envelope_shape_and_defaults(engine: Engine, tmp_path: Path) -> None:
    """List routes return exactly `{data, pagination:{page, page_size, total_items, has_more}}`."""
    del engine  # forces the session migration fixture before any request hits the DB
    with api_client(tmp_path) as (client, owner, _other):
        task_id = create_task(client, owner)
        listed = client.get("/api/v1/tasks", headers=owner)
        assert listed.status_code == 200
        body = listed.json()
        assert set(body) == {"data", "pagination"}
        assert set(body["pagination"]) == {"page", "page_size", "total_items", "has_more"}
        assert body["pagination"]["has_more"] is False
        assert body["pagination"]["page"] == 1
        assert body["pagination"]["page_size"] == LIST_PAGE_SIZE_DEFAULT == 20
        assert body["pagination"]["total_items"] == 1
        assert body["data"][0]["task_id"] == task_id
        # The Projects list pages at the same twenty (task 058, round 12).
        projects = client.get("/api/v1/projects", headers=owner).json()
        assert projects["pagination"]["page_size"] == LIST_PAGE_SIZE_DEFAULT


def test_pagination_respects_page_size_across_pages(tmp_path: Path) -> None:
    """`page_size` is honoured: three tasks paged at two yield 2 then 1."""
    with api_client(tmp_path) as (client, owner, _other):
        for _ in range(3):
            create_task(client, owner)

        first = client.get("/api/v1/tasks?page=1&page_size=2", headers=owner)
        assert first.status_code == 200
        assert first.json()["pagination"] == {
            "page": 1,
            "page_size": 2,
            "total_items": 3,
            "has_more": True,
        }
        assert len(first.json()["data"]) == 2

        second = client.get("/api/v1/tasks?page=2&page_size=2", headers=owner)
        assert second.status_code == 200
        assert second.json()["pagination"] == {
            "page": 2,
            "page_size": 2,
            "total_items": 3,
            "has_more": False,
        }
        assert len(second.json()["data"]) == 1


def test_pagination_rejects_page_size_over_the_server_cap(tmp_path: Path) -> None:
    """A `page_size` above the 200 cap is a 422 `validation_error` envelope."""
    with api_client(tmp_path) as (client, owner, _other):
        response = client.get("/api/v1/tasks?page_size=201", headers=owner)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"


# --- Error-envelope conformance ----------------------------------------------


def _flatten_api_routes(routes: Any) -> list[APIRoute]:
    """Recursively flatten `app.routes` into leaf `APIRoute`s.

    This FastAPI version represents an included router as a lazy
    `_IncludedRouter` wrapper rather than inlining its routes directly into
    `app.routes`, so a plain `isinstance(route, APIRoute)` filter over
    `app.routes` silently sees zero routes. Duck-type on `original_router`
    (rather than importing the private `_IncludedRouter` class) to recurse
    into it regardless of FastAPI's internal representation.
    """
    flattened: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            flattened.append(route)
            continue
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            flattened.extend(_flatten_api_routes(original_router.routes))
    return flattened


def _api_v1_route_cases() -> list[tuple[str, str]]:
    """Every (method, path-template) pair for real `/api/v1` routes.

    Built once, at import time, straight off the live FastAPI route table
    (`app.routes`) rather than a hand-maintained list, so a future route
    that forgets `get_current_user` fails the sweep below instead of
    silently shipping unauthenticated. No lifespan runs and no DB is
    touched: `create_app` only needs a filesystem JWKS key pair to build.
    """
    with tempfile.TemporaryDirectory(prefix="policy-atlas-route-sweep-") as tmp_dir:
        key_dir = Path(tmp_dir) / "issuer"
        settings = Settings(
            "http://dev-issuer.local",
            "route-sweep-conformance-test",
            None,
            init(key_dir),
            "http://app.example.test",
            "postgresql+psycopg://unused/unused",
        )
        app = create_app(settings=settings)
        cases: list[tuple[str, str]] = []
        for route in _flatten_api_routes(app.routes):
            if not route.path.startswith("/api/v1") or route.path in _UNAUTHENTICATED_ALLOWLIST:
                continue
            for method in sorted((route.methods or set()) - {"HEAD", "OPTIONS"}):
                if method == "GET" and route.path in _CONDITIONALLY_PUBLIC_GETS:
                    continue
                cases.append((method, route.path))
        return cases


def _fill_path_params(path_template: str) -> str:
    """Replace every `{param}` segment in a route path with a dummy UUID."""
    return re.sub(r"\{[^}]+\}", lambda _: str(uuid.uuid4()), path_template)


def _fill_non_task_path_params(path_template: str) -> str:
    """Replace every path param except `{task_id}` with a dummy UUID.

    Leaves the `{task_id}` placeholder intact so the caller can format it
    separately with an absent-vs-cross-owner task id.
    """

    def _replace(match: re.Match[str]) -> str:
        token = match.group(0)
        return token if token == "{task_id}" else str(uuid.uuid4())

    return re.sub(r"\{[^}]+\}", _replace, path_template)


_UNAUTHENTICATED_CASES = _api_v1_route_cases()


def test_unauthenticated_sweep_keeps_non_public_routes() -> None:
    """The History endpoint remains in the always-401 conformance class."""
    assert ("GET", "/api/v1/tasks/{task_id}/decisions") in _UNAUTHENTICATED_CASES

# The signed-in cross-owner sweep must cover the conditionally-public GETs
# too: against a *private* task, a signed-in outsider still gets the
# byte-identical 404 (task 033's tenancy pin — the 037 public leg must not
# have weakened it). `_UNAUTHENTICATED_CASES` excludes them by design, so
# they are added back here explicitly.
_TASK_SCOPED_GET_CASES = [
    (method, path)
    for method, path in _UNAUTHENTICATED_CASES
    if method == "GET" and "{task_id}" in path
] + [("GET", path) for path in sorted(_CONDITIONALLY_PUBLIC_GETS)]


@pytest.mark.parametrize(
    "method,path_template",
    _UNAUTHENTICATED_CASES,
    ids=[f"{method} {path}" for method, path in _UNAUTHENTICATED_CASES],
)
def test_every_api_v1_route_is_unauthenticated_without_a_token(
    tmp_path: Path, method: str, path_template: str
) -> None:
    """Every real `/api/v1` route gives the same 401 envelope and bearer challenge.

    Bodies are `{}` for routes that expect one: 401 must win before any
    request-body validation runs.
    """
    path = _fill_path_params(path_template)
    json_body: dict[str, Any] | None = {} if method in {"POST", "PATCH", "PUT", "DELETE"} else None
    with api_client(tmp_path) as (client, _owner, _other):
        response = client.request(method, path, json=json_body)
        assert response.status_code == 401, (
            f"{method} {path_template} did not 401: {response.status_code} {response.text}"
        )
        assert response.headers["WWW-Authenticate"] == "Bearer"
        body = response.json()
        assert set(body) == {"error"}
        assert set(body["error"]) == {"code", "message"}
        assert body["error"]["code"] == "unauthenticated"


@pytest.mark.parametrize("path_template", sorted(_CONDITIONALLY_PUBLIC_GETS))
def test_conditionally_public_gets_hide_private_and_unknown_tasks_and_open_public_ones(
    tmp_path: Path, path_template: str
) -> None:
    """Public GETs are tokenless only for active shared tasks, never 401."""
    templated = _fill_non_task_path_params(path_template)
    if path_template.endswith("/chunks/{chunk_id}/context"):
        templated = f"{templated}?quote=excerpt"
    with api_client(tmp_path) as (client, owner, _other):
        task_id = create_task(client, owner)
        private = client.get(templated.format(task_id=task_id))
        unknown = client.get(templated.format(task_id=uuid.uuid4()))

        assert private.status_code == unknown.status_code == 404, path_template
        assert private.content == unknown.content, path_template
        assert private.json()["error"]["code"] == "not_found"

        shared = client.patch(
            f"/api/v1/tasks/{task_id}", headers=owner, json={"is_public": True}
        )
        assert shared.status_code == 200, shared.text
        response = client.get(templated.format(task_id=task_id))
        assert response.status_code in {200, 404}, (path_template, response.text)
        if path_template in _PUBLIC_STRUCTURAL_GETS:
            assert response.status_code == 200, (path_template, response.text)


@pytest.mark.parametrize(
    "path_template",
    [path for _, path in _TASK_SCOPED_GET_CASES],
    ids=[path for _, path in _TASK_SCOPED_GET_CASES],
)
def test_task_scoped_get_routes_hide_ownership_with_byte_identical_404(
    tmp_path: Path, path_template: str
) -> None:
    """404 `not_found` hides ownership on every task-scoped GET route.

    Non-GET routes under `/api/v1/tasks/{task_id}...` are skipped here
    (see `_TASK_SCOPED_GET_CASES`): their absent/foreign-task 404s are
    covered by mutation-path tests elsewhere (e.g. the archive conflict test
    below), not by this byte-identical read sweep.
    """
    templated = _fill_non_task_path_params(path_template)
    with api_client(tmp_path) as (client, owner, other):
        task_id = create_task(client, owner)

        never_existed = client.get(templated.format(task_id=uuid.uuid4()), headers=other)
        cross_owner = client.get(templated.format(task_id=task_id), headers=other)

        assert never_existed.status_code == cross_owner.status_code == 404, (
            f"{path_template}: expected 404/404, got "
            f"{never_existed.status_code}/{cross_owner.status_code}"
        )
        assert never_existed.content == cross_owner.content, path_template
        assert never_existed.json()["error"]["code"] == "not_found"


def test_validation_error_details_carry_loc_and_type(tmp_path: Path) -> None:
    """422 `validation_error` preserves a `details` list keyed by `loc`/`type`."""
    with api_client(tmp_path) as (client, owner, _other):
        response = client.get("/api/v1/tasks?page_size=201", headers=owner)
        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "validation_error"
        details = error["details"]
        assert isinstance(details, list)
        assert len(details) >= 1
        for detail in details:
            assert set(detail) == {"loc", "type"}


def test_archive_while_a_run_is_active_is_run_active_conflict(
    engine: Engine, tmp_path: Path
) -> None:
    """409 `run_active`: archiving a task with a running capability_run row conflicts."""
    with api_client(tmp_path) as (client, owner, _other):
        task_id = create_task(client, owner)
        run_id = uuid.uuid4()
        with engine.begin() as conn:
            scope_id = uuid.uuid4()
            conn.execute(
                evidence_scope.insert().values(
                    evidence_scope_id=scope_id,
                    task_id=uuid.UUID(task_id),
                    intent="conformance sweep",
                    context={},
                    created_at=datetime.now(UTC),
                )
            )
            conn.execute(
                capability_run.insert().values(
                    capability_run_id=run_id,
                    task_id=uuid.UUID(task_id),
                    evidence_scope_id=scope_id,
                    capability="evidence_search",
                    plan_id=uuid.uuid4(),
                    plan_version=1,
                    status="running",
                    session_id=None,
                    started_at=datetime.now(UTC),
                    ended_at=None,
                )
            )
        try:
            response = client.post(f"/api/v1/tasks/{task_id}/archive", headers=owner)
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "run_active"
        finally:
            # Leave no `running` row behind: a later test's fresh app lifespan runs
            # the orphan-sweep startup check over every `running` row in the shared
            # test DB, and this row was inserted directly, without an attaching event.
            with engine.begin() as conn:
                conn.execute(
                    capability_run.update()
                    .where(capability_run.c.capability_run_id == run_id)
                    .values(status="aborted", ended_at=datetime.now(UTC))
                )


# --- Naming conformance -------------------------------------------------------

_SEGMENT_RE = re.compile(r"^[a-z0-9_-]+$")
_PROPERTY_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_LEAKED_NAMES = ("policy_atlas", "runner", "agent", "harness")

# `Task Agent` is product vocabulary from task 044 (the `/task-agent-turns`
# route and the `TaskAgent*` contract models), not the internal runtime agent
# this invariant guards, so it is removed before the `agent` check runs.
_PRODUCT_TOKENS = ("task-agent", "task_agent", "taskagent")


def _without_product_tokens(name: str) -> str:
    lowered = name.lower()
    for token in _PRODUCT_TOKENS:
        lowered = lowered.replace(token, "")
    return lowered


def _built_openapi_schema(tmp_path: Path) -> dict[str, Any]:
    """Build the app in-process and return its generated OpenAPI document."""
    key_dir = tmp_path / "openapi-issuer"
    settings = Settings(
        "http://dev-issuer.local",
        "openapi-conformance-test",
        None,
        init(key_dir),
        "http://app.example.test",
        "postgresql+psycopg://unused/unused",
    )
    document: dict[str, Any] = create_app(settings=settings).openapi()
    return document


def test_path_segments_are_lower_snake_or_params(tmp_path: Path) -> None:
    """Every path segment matches the naming regex, params aside."""
    schema = _built_openapi_schema(tmp_path)
    for path in schema["paths"]:
        for segment in path.split("/"):
            if not segment:
                continue
            if segment.startswith("{") and segment.endswith("}"):
                continue
            assert _SEGMENT_RE.fullmatch(segment), f"non-conforming path segment: {segment!r}"


def test_component_schema_properties_are_snake_case(tmp_path: Path) -> None:
    """Every component schema property key is snake_case."""
    schema = _built_openapi_schema(tmp_path)
    components = schema.get("components", {}).get("schemas", {})
    for schema_name, component in components.items():
        for key in component.get("properties", {}):
            assert _PROPERTY_RE.fullmatch(key), (
                f"non-snake_case property {key!r} on component {schema_name!r}"
            )


def test_no_internal_module_names_leak_into_paths_or_schema_names(tmp_path: Path) -> None:
    """Neither paths nor component schema names surface internal module vocabulary."""
    schema = _built_openapi_schema(tmp_path)
    paths = list(schema["paths"])
    schema_names = list(schema.get("components", {}).get("schemas", {}))
    for leaked in _LEAKED_NAMES:
        assert not any(leaked in _without_product_tokens(path) for path in paths), leaked
        assert not any(leaked in _without_product_tokens(name) for name in schema_names), leaked


# --- response_model whitelist spot check -------------------------------------


def test_get_task_response_contains_only_task_out_fields(tmp_path: Path) -> None:
    """`GET` a task and assert no ORM leakage beyond the `TaskOut` field set."""
    with api_client(tmp_path) as (client, owner, _other):
        task_id = create_task(client, owner)
        response = client.get(f"/api/v1/tasks/{task_id}", headers=owner)
        assert response.status_code == 200
        assert set(response.json()) == set(TaskOut.model_fields)


# --- the two OpenAPI documents (task 065, B7) --------------------------------


@pytest.mark.slow
def test_ops_paths_live_only_in_the_ops_document(tmp_path: Path) -> None:
    """The public document has no ops path; the ops document has only ops paths and health."""
    public = _built_openapi_schema(tmp_path)
    assert not any(path.startswith("/api/v1/ops") for path in public["paths"])

    ops = build_openapi_schema(mode="ops")
    assert ops["info"]["title"] == "Policy Atlas Ops API"
    assert any(path.startswith("/api/v1/ops/") for path in ops["paths"])
    assert all(
        path in {"/healthz", "/readyz"} or path.startswith("/api/v1/ops/")
        for path in ops["paths"]
    ), sorted(ops["paths"])
