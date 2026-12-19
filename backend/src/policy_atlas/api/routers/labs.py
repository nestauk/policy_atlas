"""Labs routes: the web page's front door to the Labs operation layer.

Every route answers 404 unless ``POLICY_ATLAS_LABS=1``. Access comes from the
task (see ``labs/operations.py`` for the grade each effect needs).
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.engine import Engine

from policy_atlas.api.auth import AuthenticatedUser
from policy_atlas.api.contract.labs import LabsObjectOut, LabsOperationOut
from policy_atlas.api.deps import get_current_user, get_engine, get_executor, get_settings
from policy_atlas.api.settings import Settings
from policy_atlas.labs.operations import run_operation


def _labs_on(settings: Annotated[Settings, Depends(get_settings)]) -> None:
    if not settings.labs_enabled:
        raise HTTPException(status_code=404)


router = APIRouter(
    prefix="/api/v1/tasks/{task_id}/labs",
    tags=["labs"],
    dependencies=[Depends(get_current_user), Depends(_labs_on)],
)

User = Annotated[AuthenticatedUser, Depends(get_current_user)]
EngineDep = Annotated[Engine, Depends(get_engine)]
ExecutorDep = Annotated[ThreadPoolExecutor, Depends(get_executor)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def _run(
    name: str,
    args: dict[str, Any],
    *,
    task_id: uuid.UUID,
    user: AuthenticatedUser,
    engine: Engine,
    executor: ThreadPoolExecutor,
    settings: Settings,
) -> dict[str, Any]:
    return run_operation(
        engine=engine,
        executor=executor,
        settings=settings,
        task_id=task_id,
        user_id=user.user_id,
        agent=None,
        name=name,
        args=args,
    )


@router.get("/operations", response_model=list[LabsOperationOut])
def list_operations(
    task_id: uuid.UUID,
    user: User,
    engine: EngineDep,
    executor: ExecutorDep,
    settings: SettingsDep,
) -> list[dict[str, Any]]:
    """List every Labs operation with its input schema."""
    out = _run(
        "list_operations",
        {},
        task_id=task_id,
        user=user,
        engine=engine,
        executor=executor,
        settings=settings,
    )
    return list(out["operations"])


@router.post("/operations/{name}", response_model=dict[str, Any])
def call_operation(
    task_id: uuid.UUID,
    name: str,
    user: User,
    engine: EngineDep,
    executor: ExecutorDep,
    settings: SettingsDep,
    args: Annotated[dict[str, Any], Body()],
) -> dict[str, Any]:
    """Run one operation as the signed-in person and return its result."""
    return _run(
        name, args, task_id=task_id, user=user, engine=engine, executor=executor, settings=settings
    )


@router.get("/objects", response_model=list[LabsObjectOut])
def list_objects(
    task_id: uuid.UUID,
    user: User,
    engine: EngineDep,
    executor: ExecutorDep,
    settings: SettingsDep,
    kind: Annotated[str | None, Query()] = None,
) -> list[dict[str, Any]]:
    """List this task's Labs objects, newest first, optionally of one kind."""
    args = {} if kind is None else {"kind": kind}
    out = _run(
        "list_objects",
        args,
        task_id=task_id,
        user=user,
        engine=engine,
        executor=executor,
        settings=settings,
    )
    return list(out["objects"])


@router.get("/objects/{object_id}", response_model=LabsObjectOut)
def get_object(
    task_id: uuid.UUID,
    object_id: str,
    user: User,
    engine: EngineDep,
    executor: ExecutorDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    """Read one Labs object."""
    out = _run(
        "get_object",
        {"id": object_id},
        task_id=task_id,
        user=user,
        engine=engine,
        executor=executor,
        settings=settings,
    )
    return dict(out["object"])
