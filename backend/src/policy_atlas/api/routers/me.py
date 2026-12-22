"""The caller's own identity, and the one place a user row is provisioned.

`GET /api/v1/me` is both a read and — on a person's first call — a write, and
contract § 2 states the asymmetry rather than leaving a reviewer to guess it.
§ 3a rejects an `event_log` trace partly on the grounds that writing inside a
GET is wrong; the difference is arity. Just-in-time provisioning is a
**once-per-user** insert that no-ops on every subsequent call, whereas a trace
would be a write on **every** read. Both rules survive.

**`ON CONFLICT DO NOTHING`, never `DO UPDATE`.** Sign-in happens far more
often than enrolment, and `DO UPDATE` would let every sign-in overwrite the
`display_name`, `email` and `is_admin` that ops set out of band — silently, and
with a one-line spec a test would stay green forever. Ops enrolment is the
upsert that updates; this one only ever creates.

`PATCH /api/v1/me` lets a person change their own `display_name`, and nothing
else. The email, the organisation and the administrator flag stay ops-owned.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends
from sqlalchemy import select, update
from sqlalchemy.engine import Connection

from policy_atlas.api.auth import AuthenticatedUser
from policy_atlas.api.contract import (
    FeatureOut,
    MeOut,
    MeUpdate,
    OrganisationRef,
    TaskQuotaOut,
)
from policy_atlas.api.deps import get_conn, get_current_user, get_settings
from policy_atlas.api.identity import provision_user
from policy_atlas.api.routers.common import (
    effective_limits,
    feature_access,
    feature_order,
    tasks_created_since,
)
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import app_user, organisation

log = structlog.get_logger()

router = APIRouter(
    prefix="/api/v1/me",
    tags=["me"],
    dependencies=[Depends(get_current_user)],
)


@router.get("", response_model=MeOut)
def get_me(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> MeOut:
    """Return the caller's identity row, provisioning it on first call.

    The insert carries only what the API can know: the subject, and a display
    name derived from it. `email`, `org_id` and `is_admin` are ops-owned and
    are never written here — not even as explicit NULLs on the conflict path,
    because `DO NOTHING` means the statement touches an existing row not at
    all.

    Args:
        user: The authenticated caller.
        conn: Open database connection.
        settings: Application settings (the yearly task quota, the starting features).

    Returns:
        The caller's identity, with their organisation resolved by name, and
        their task quota unless they are exempt, and their
        features in the New page's order.
    """
    provision_user(conn, user.user_id)
    # The first time the person opens the app: the
    # ops pages tell an invitation still waiting from one used. Later calls
    # match no row and write nothing.
    conn.execute(
        update(app_user)
        .where(app_user.c.user_id == user.user_id, app_user.c.first_signed_in_at.is_(None))
        .values(first_signed_in_at=datetime.now(UTC))
    )
    row = conn.execute(
        select(
            app_user.c.user_id,
            app_user.c.display_name,
            app_user.c.email,
            app_user.c.is_admin,
            app_user.c.org_id,
            organisation.c.name.label("org_name"),
        )
        .select_from(
            app_user.outerjoin(organisation, organisation.c.org_id == app_user.c.org_id)
        )
        .where(app_user.c.user_id == user.user_id)
    ).mappings().one()
    # One of the closed list of `is_admin` readers: the
    # caller's own row, projected back to the caller. Nothing here decides
    # access; the frontend uses it to say plainly that a wider list spans
    # organisations.
    org = (
        OrganisationRef(org_id=row["org_id"], name=row["org_name"])
        if row["org_id"] is not None
        else None
    )
    # The limit is the resolved one (own override, else the
    # organisation's, else the setting); ``None`` hides the quota band.
    limits = effective_limits(conn, user.user_id, settings=settings)
    access = feature_access(conn, user.user_id, settings=settings)
    return MeOut(
        user_id=row["user_id"],
        display_name=row["display_name"],
        email=row["email"],
        organisation=org,
        is_admin=row["is_admin"],
        task_quota=(
            None
            if limits.task_quota is None
            else TaskQuotaOut(
                used=tasks_created_since(conn, user.user_id, days=365),
                limit=limits.task_quota,
            )
        ),
        features=[
            FeatureOut(key=key, enabled=access[key].enabled) for key in feature_order(conn)
        ],
        labs=settings.labs_enabled,
    )


@router.patch("", response_model=MeOut)
def rename_me(
    payload: MeUpdate,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> MeOut:
    """Change the caller's own name.

    The name is the only field a person can change here. The email, the
    organisation and the administrator flag stay with the operations team.

    Args:
        payload: The new name.
        user: The authenticated caller.
        conn: Open database connection.
        settings: Application settings.

    Returns:
        The caller's identity with the new name.
    """
    provision_user(conn, user.user_id)
    conn.execute(
        update(app_user)
        .where(app_user.c.user_id == user.user_id)
        .values(display_name=payload.display_name)
    )
    # The id only, never the name: an operator can then see that a name changed.
    log.info("me.renamed", user_id=user.user_id)
    return get_me(user, conn, settings)
