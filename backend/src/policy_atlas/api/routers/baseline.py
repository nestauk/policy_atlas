"""The baseline's measures, drivers and powers, and the user's corrections to the measures.

The read is public-readable like the longlist's reads (``_readable``). The
three writes are owner-only (``accessible_task(write=True)``) and are refused
with 409 ``check_in_not_open`` unless the baseline check-in is open, decided
under the task's row lock (``api/locks.py``) from the stored walk and its
steering events.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.app import ApiConflict
from policy_atlas.api.auth import AuthenticatedUser
from policy_atlas.api.contract import BaselineMeasureOut, BaselineOut, MeasureIn, MeasurePatch
from policy_atlas.api.correction_scores import Correction, Corrections
from policy_atlas.api.deps import get_conn, get_current_user, get_engine, get_optional_user
from policy_atlas.api.locks import task_lock
from policy_atlas.api.read_models.baseline import baseline_out
from policy_atlas.api.routers.access import NOT_FOUND_DETAIL, accessible_task
from policy_atlas.api.routers.read_models import _readable
from policy_atlas.options_scoping.baseline.measures import (
    CheckInNotOpen,
    MeasureNotFound,
    add_measure,
    change_measure,
    remove_measure,
)

router = APIRouter(prefix="/api/v1/tasks", tags=["baseline"])

_NOT_OPEN = "The list of measures can be changed only while the baseline check-in is open."


@router.get("/{task_id}/baseline", response_model=BaselineOut)
def get_baseline(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> BaselineOut:
    """Return the baseline's measures (removed ones marked), drivers and powers, or 404."""
    _readable(conn, task_id, user)
    result = baseline_out(conn, task_id)
    if result is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return result


def _measure(engine: Engine, task_id: uuid.UUID, measure_id: uuid.UUID) -> BaselineMeasureOut:
    with engine.connect() as conn:
        result = baseline_out(conn, task_id)
    found = next(
        (m for m in (result.measures if result else []) if m.measure_id == measure_id), None
    )
    if found is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return found


def _write(
    engine: Engine, task_id: uuid.UUID, user: AuthenticatedUser, apply: Any
) -> Any:
    """Run one correction under the task's row lock, mapping refusals to HTTP errors."""
    with engine.begin() as conn:
        accessible_task(conn, task_id=task_id, user_id=user.user_id, write=True, for_update=True)
        task_lock(conn, task_id)
        try:
            return apply(conn)
        except CheckInNotOpen:
            raise ApiConflict("check_in_not_open", _NOT_OPEN) from None
        except MeasureNotFound:
            raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL) from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None


def _values(model: MeasureIn | MeasurePatch) -> dict[str, Any]:
    values = model.model_dump(mode="json", exclude_unset=True)
    if "name" in values and values["name"] is None:
        raise HTTPException(status_code=422, detail="a measure needs a name")
    if "events" in values and values["events"] is None:
        values["events"] = []
    return values


@router.post(
    "/{task_id}/baseline/measures",
    response_model=BaselineMeasureOut,
    status_code=status.HTTP_201_CREATED,
)
def post_measure(
    task_id: uuid.UUID,
    payload: MeasureIn,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    engine: Annotated[Engine, Depends(get_engine)],
) -> BaselineMeasureOut:
    """Add a measure as the user's, while the baseline check-in is open."""
    values = _values(payload)
    measure_id: uuid.UUID = _write(
        engine, task_id, user, lambda conn: add_measure(conn, task_id=task_id, values=values)
    )
    return _measure(engine, task_id, measure_id)


@router.patch("/{task_id}/baseline/measures/{measure_id}", response_model=BaselineMeasureOut)
def patch_measure(
    task_id: uuid.UUID,
    measure_id: uuid.UUID,
    payload: MeasurePatch,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    engine: Annotated[Engine, Depends(get_engine)],
) -> BaselineMeasureOut:
    """Correct a measure; the value before the first change is kept in `changed_from`."""
    values = _values(payload)
    _write(
        engine,
        task_id,
        user,
        lambda conn: change_measure(conn, task_id=task_id, measure_id=measure_id, values=values),
    )
    corrections.append(Correction("baseline_measure_correction", measure_id))
    return _measure(engine, task_id, measure_id)


@router.delete(
    "/{task_id}/baseline/measures/{measure_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_measure(
    task_id: uuid.UUID,
    measure_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    corrections: Corrections,
    engine: Annotated[Engine, Depends(get_engine)],
) -> Response:
    """Remove a measure: it is marked removed and kept, and leaves every later step's input."""
    _write(
        engine,
        task_id,
        user,
        lambda conn: remove_measure(conn, task_id=task_id, measure_id=measure_id),
    )
    corrections.append(Correction("baseline_measure_correction", measure_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
