"""The release before this one reads what this release sends.

At most two releases run side by side, so a shape may gain a field or a value
and the release before must ignore what it does not know. The fixtures in
``tests/fixtures/release_before/`` were taken from that release: its public
schemas (``openapi-before-schemas.json``, trimmed to the run and event-stream
shapes) and the events one stub Evidence search run stored.

What this proves: every answer and frame this release sends still carries each
field the release before requires, with a value its schema allows, except the
one documented new value (the run status ``queued``); a new frame type matches
no frame the release before knows, so its reader's switch on ``type`` has no
case for it; and this release's mapper sends nothing for an event type it does
not know (an API process of one release reading events a worker of the next
release wrote).

What it cannot prove: how the release before's browser code acts on a frame it
does not know or on ``queued`` (that is its own code, read and tested in the
frontend lane: an unknown status shows as "in progress"); and shapes outside
the run and event-stream ones.

The start routes are compared as schemas: ``start-routes-before.json`` holds
each start route's success code and answer schema from the release before,
with its references written out.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Engine

from policy_atlas.api.contract import RunOut
from policy_atlas.api.contract.sse import (
    ArtefactSectionDeltaFrame,
    RunResumedFrame,
    RunStatusFrame,
    StageRestartedFrame,
)
from policy_atlas.api.export_openapi import build_openapi_schema
from policy_atlas.api.routers.sse import _frames_for_row

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "release_before"
_SCHEMAS: dict[str, Any] = json.loads(
    (_FIXTURES / "openapi-before-schemas.json").read_text()
)["components"]["schemas"]


def _problems(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Where ``value`` breaks what the old reader expects; extra fields are allowed.

    A small reader of the schema keywords these shapes use: ``$ref``,
    ``anyOf`` / ``oneOf``, ``const``, ``enum``, ``type``, ``required``,
    ``properties`` and ``items``.
    """
    if "$ref" in schema:
        return _problems(value, _SCHEMAS[schema["$ref"].rsplit("/", 1)[1]], path)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            found = [_problems(value, option, path) for option in schema[key]]
            return [] if any(not each for each in found) else min(found, key=len)
    if "const" in schema and value != schema["const"]:
        return [f"{path}: {value!r} is not {schema['const']!r}"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{path}: {value!r} is not one of the old values"]
    kinds: dict[str, type | tuple[type, ...]] = {
        "object": dict,
        "array": list,
        "string": str,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
        "null": type(None),
    }
    expected = schema.get("type")
    if isinstance(expected, str) and not isinstance(value, kinds[expected]):
        return [f"{path}: {type(value).__name__} is not {expected}"]
    problems: list[str] = []
    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                problems.append(f"{path}.{name}: missing")
        for name, field in schema.get("properties", {}).items():
            if name in value:
                problems += _problems(value[name], field, f"{path}.{name}")
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            problems += _problems(item, schema["items"], f"{path}[{index}]")
    return problems


def _old_frame(frame: dict[str, Any]) -> list[str]:
    return _problems(frame, {"$ref": "#/components/schemas/SseFrame"})


def test_frames_mapped_from_the_release_befores_events_satisfy_its_reader(
    engine: Engine,
) -> None:
    stored = json.loads((_FIXTURES / "events-evidence_search.json").read_text())
    task_id = uuid.uuid4()
    frames: list[dict[str, Any]] = []
    with engine.connect() as conn:
        for index, row in enumerate(stored):
            frames += _frames_for_row(
                conn,
                task_id=task_id,
                row={
                    **row,
                    "run_id": None,
                    "occurred_at": datetime(2026, 12, 9, tzinfo=UTC),
                    "event_id": uuid.uuid4(),
                    "sequence": row.get("sequence", index + 1),
                },
                all_events=[],
            )
    assert frames
    assert {frame["type"]: _old_frame(frame) for frame in frames} == {
        frame["type"]: [] for frame in frames
    }


def test_new_fields_and_the_new_status_are_the_only_differences_an_old_reader_sees() -> None:
    now = datetime(2026, 12, 10, tzinfo=UTC)
    run = RunOut.model_validate(
        {
            "capability_run_id": uuid.uuid4(),
            "task_id": uuid.uuid4(),
            "plan_id": uuid.uuid4(),
            "plan_version": 1,
            "status": "queued",
            "started_at": now,
            "first_claimed_at": None,
            "waiting_reason": "no_worker",
        }
    ).model_dump(mode="json")
    assert _problems(run, _SCHEMAS["RunOut"]) == [
        "$.status: 'queued' is not one of the old values"
    ]
    running = {**run, "status": "running", "first_claimed_at": now.isoformat()}
    assert _problems(running, _SCHEMAS["RunOut"]) == []

    delta = ArtefactSectionDeltaFrame(
        type="artefact.section_delta",
        index=1,
        text="more",
        mode="append",
        occurred_at=now,
        attempt=3,
        start=40,
    ).model_dump(mode="json")
    assert _old_frame(delta) == []
    queued = RunStatusFrame(
        type="run.status",
        capability_run_id=uuid.uuid4(),
        status="queued",
        sequence=1,
        occurred_at=now,
    ).model_dump(mode="json")
    assert _old_frame(queued) == ["$.status: 'queued' is not one of the old values"]


def test_a_new_frame_type_matches_no_frame_the_release_before_knows() -> None:
    now = datetime(2026, 12, 10, tzinfo=UTC)
    for frame in (
        RunResumedFrame(
            type="run.resumed", capability_run_id=uuid.uuid4(), sequence=2, occurred_at=now
        ),
        StageRestartedFrame(type="stage.restarted", stage="screen", sequence=3, occurred_at=now),
    ):
        assert _old_frame(frame.model_dump(mode="json")) != []


def test_the_mapper_sends_nothing_for_an_event_type_it_does_not_know(engine: Engine) -> None:
    with engine.connect() as conn:
        frames = _frames_for_row(
            conn,
            task_id=uuid.uuid4(),
            row={
                "event_type": "run.something_a_later_release_writes",
                "payload": {"capability_run_id": str(uuid.uuid4()), "status": "running"},
                "run_id": None,
                "sequence": 7,
                "occurred_at": datetime(2026, 12, 10, tzinfo=UTC),
                "event_id": uuid.uuid4(),
            },
            all_events=[],
        )
    assert frames == []


def _resolved(schema: Any, components: dict[str, Any]) -> Any:
    if isinstance(schema, dict):
        if "$ref" in schema:
            return _resolved(components[schema["$ref"].rsplit("/", 1)[1]], components)
        return {key: _resolved(value, components) for key, value in schema.items()}
    if isinstance(schema, list):
        return [_resolved(item, components) for item in schema]
    return schema


def _still_read(old: dict[str, Any], new: dict[str, Any], path: str) -> list[str]:
    """Where ``new`` drops or changes what ``old`` promised; new fields and values are allowed."""
    for key in ("anyOf", "oneOf"):
        if key in old:
            options = new.get(key, [new])
            return [
                f"{path}: an old {key} branch is gone"
                for branch in old[key]
                if all(_still_read(branch, option, path) for option in options)
            ]
    problems = [
        f"{path}: {key} {old[key]!r} became {new.get(key)!r}"
        for key in ("type", "const", "format")
        if key in old and old[key] != new.get(key)
    ]
    problems += [
        f"{path}: value {value!r} is gone"
        for value in old.get("enum", [])
        if value not in new.get("enum", [value])
    ]
    problems += [
        f"{path}.{name}: no longer required"
        for name in old.get("required", [])
        if name not in new.get("required", [])
    ]
    for name, field in old.get("properties", {}).items():
        if name not in new.get("properties", {}):
            problems.append(f"{path}.{name}: missing")
        else:
            problems += _still_read(field, new["properties"][name], f"{path}.{name}")
    for key in ("items", "additionalProperties"):
        if isinstance(old.get(key), dict):
            problems += _still_read(old[key], new.get(key) or {}, f"{path}[{key}]")
    return problems


def test_each_start_route_answers_with_the_code_and_body_of_the_release_before() -> None:
    before = json.loads((_FIXTURES / "start-routes-before.json").read_text())
    document = build_openapi_schema()
    problems: list[str] = []
    for route, old in before.items():
        responses = document["paths"][route]["post"]["responses"]
        code = next(int(code) for code in responses if code.startswith("2"))
        if code != old["code"]:
            problems.append(f"{route}: answers {code}, not {old['code']}")
            continue
        schema = responses[str(code)]["content"]["application/json"]["schema"]
        new = _resolved(schema, document["components"]["schemas"])
        problems += _still_read(old["schema"], new, route)
    assert problems == []
