"""Ops routes for features: who can use which part of Policy Atlas (ADR 0052).

Mounted beside :mod:`policy_atlas.api.routers.ops` on the operations service
only, behind the same ops-role check. The writes live in
:mod:`policy_atlas.ops.features`; a person's access is worked out by
``feature_access_for`` in :mod:`policy_atlas.api.routers.common`, the same
function task creation and ``/me`` use. Every write leaves one ``ops_action``
row in the same transaction, naming the feature, the subject and the value
before and after.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.api.auth import AuthenticatedUser
from policy_atlas.api.contract.ops import (
    BulkFeatures,
    BulkOut,
    CohortOut,
    FeatureDefaultOut,
    FeatureDefaultSet,
    FeatureOrderSet,
    FeatureSettings,
    FeaturesOut,
    FeatureSubjectOut,
    OrganisationOut,
)
from policy_atlas.api.deps import get_conn, get_settings
from policy_atlas.api.routers.common import feature_access_for, feature_defaults, feature_order
from policy_atlas.api.routers.ops import (
    _bulk,
    _cohort_rows,
    _organisation_out,
    after_commit,
    audit,
    feature_settings_out,
    features_by_subject,
    list_organisations,
    require_ops,
)
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import app_user
from policy_atlas.ops import features
from policy_atlas.ops.errors import NotFound

router = APIRouter(
    prefix="/api/v1/ops",
    tags=["ops"],
    dependencies=[Depends(after_commit), Depends(require_ops)],
)

Actor = Annotated[AuthenticatedUser, Depends(require_ops)]
Conn = Annotated[Connection, Depends(get_conn)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def _has_setting(settings: FeatureSettings) -> bool:
    """Whether a subject has at least one setting of its own."""
    return any(value is not None for value in settings.model_dump().values())


def _features_out(conn: Connection, settings: Settings) -> FeaturesOut:
    """The Features page: defaults with counts, and every subject with a setting."""
    access = feature_access_for(conn, None, settings=settings)
    defaults = feature_defaults(conn, settings=settings)
    rows = [
        FeatureDefaultOut(
            key=key, enabled=defaults[key].enabled, people=len(access),
            people_with_access=sum(person[key].enabled for person in access.values()),
        )
        for key in feature_order(conn)
    ]
    subjects = [
        FeatureSubjectOut(kind="organisation", id=str(org.org_id), name=org.name,
                          people=org.people, features=org.features)
        for org in list_organisations(conn) if _has_setting(org.features)
    ] + [
        FeatureSubjectOut(kind="cohort", id=str(group.cohort_id), name=group.name,
                          people=group.people, features=group.features)
        for group in _cohort_rows(conn) if _has_setting(group.features)
    ]
    people = features_by_subject(conn, "user_id")
    for user_id, name, email in conn.execute(
        select(app_user.c.user_id, app_user.c.display_name, app_user.c.email)
        .where(app_user.c.user_id.in_(list(people)))
        .order_by(app_user.c.display_name, app_user.c.user_id)
    ):
        subjects.append(FeatureSubjectOut(
            kind="person", id=user_id, name=name, email=email,
            features=feature_settings_out(people[user_id]),
        ))
    return FeaturesOut(features=rows, subjects=subjects)


@router.get("/features", response_model=FeaturesOut)
def list_features(conn: Conn, settings: AppSettings) -> FeaturesOut:
    """List the features with their defaults and counts, and every subject with a setting."""
    return _features_out(conn, settings)


@router.post("/features/order", response_model=FeaturesOut)
def set_feature_order(
    body: FeatureOrderSet, request: Request, actor: Actor, conn: Conn, settings: AppSettings
) -> FeaturesOut:
    """Save the order of the features on the product's New page, the same for everyone."""
    change = features.set_order(conn, order=body.features)
    audit(request, conn, actor=actor.user_id, action="feature.order",
          target=change.audit_target())
    return _features_out(conn, settings)


@router.post("/features/{feature}/default", response_model=FeaturesOut)
def set_feature_default(
    feature: str, body: FeatureDefaultSet, request: Request, actor: Actor, conn: Conn,
    settings: AppSettings,
) -> FeaturesOut:
    """Turn a feature on or off by default for everyone without a setting."""
    try:
        change = features.set_default(conn, feature=feature, enabled=body.enabled,
                                      settings=settings)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from None
    audit(request, conn, actor=actor.user_id, action="feature.default",
          target=change.audit_target())
    return _features_out(conn, settings)


@router.post("/people/features", response_model=BulkOut)
def set_people_features(
    body: BulkFeatures, request: Request, actor: Actor, conn: Conn
) -> BulkOut:
    """Set the same feature settings for every selected person, one audit row each."""
    values = body.model_dump(exclude={"user_ids"})
    # Each change's before and after, for its audit row; a failure has none.
    targets: dict[str, str] = {}

    def run(user_id: str) -> str:
        change = features.set_features(conn, user_id=user_id, values=values)
        targets[user_id] = change.audit_target()
        return change.summary()

    return _bulk(
        request=request, actor=actor.user_id, conn=conn,
        # One audit row per person, even when an id is sent twice.
        user_ids=list(dict.fromkeys(body.user_ids)),
        action="person.features", run=run,
        target_of=lambda user_id: targets.get(user_id, user_id),
    )


@router.post("/cohorts/{cohort_id}/features", response_model=CohortOut)
def set_cohort_features(
    cohort_id: uuid.UUID, body: FeatureSettings, request: Request, actor: Actor, conn: Conn
) -> CohortOut:
    """Set or clear a cohort's feature settings."""
    try:
        change = features.set_features(conn, cohort_id=cohort_id, values=body.model_dump())
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from None
    audit(request, conn, actor=actor.user_id, action="cohort.features",
          target=change.audit_target())
    return _cohort_rows(conn, cohort_id)[0]


@router.post("/organisations/{org_id}/features", response_model=OrganisationOut)
def set_organisation_features(
    org_id: uuid.UUID, body: FeatureSettings, request: Request, actor: Actor, conn: Conn
) -> OrganisationOut:
    """Set or clear an organisation's feature settings."""
    try:
        change = features.set_features(conn, org_id=org_id, values=body.model_dump())
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from None
    audit(request, conn, actor=actor.user_id, action="org.features",
          target=change.audit_target())
    return _organisation_out(conn, org_id)
