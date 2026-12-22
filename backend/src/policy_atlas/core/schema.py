"""SQLAlchemy Core table metadata — fifty tables plus one read view.

No deferred columns (no same_content_as or lineage key).
"""

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ColumnElement,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    cast,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.engine import Dialect
from sqlalchemy.sql.elements import BindParameter
from sqlalchemy.types import UserDefinedType

from policy_atlas.core import invite_code

metadata = MetaData()


def vector_literal(value: Any) -> str:
    """Return pgvector's text form of a vector, ``'[a,b,...]'``.

    One formatter for the column's bind processor and for a query vector passed
    as a literal, so the stored and the searched
    vectors are always written the same way.
    """
    return "[" + ",".join(repr(float(v)) for v in value) + "]"


class Vector(UserDefinedType[list[float]]):
    """The pgvector ``vector(n)`` column type, without the pgvector Python package.

    pgvector is a PostgreSQL extension that stores a list of numbers (an embedding)
    in a compact binary form and compares them in SQL. The app uses no Python
    library for it: a vector goes to the database as text such as
    ``'[0.1,0.2]'``, cast to ``vector(n)`` in the SQL, and comes back as the same
    text form, which this type parses into a list of floats. The database keeps
    single-precision (float32) numbers, so a value read back can differ from the
    one sent after about the seventh significant digit.

    Args:
        dimensions: The number of values every vector in the column holds.
    """

    cache_ok = True

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    def get_col_spec(self, **kw: Any) -> str:
        """Return the column type as PostgreSQL spells it, e.g. ``vector(1536)``."""
        return f"vector({self.dimensions})"

    def bind_expression(self, bindvalue: BindParameter[list[float]]) -> Any:
        """Cast the bound text to ``vector(n)`` in the SQL itself."""
        return cast(bindvalue, self)

    def bind_processor(self, dialect: Dialect) -> Callable[[Any], str | None]:
        """Turn a list of floats into pgvector's text form, ``'[a,b,...]'``."""

        def process(value: Any) -> str | None:
            if value is None:
                return None
            return vector_literal(value)

        return process

    def result_processor(
        self, dialect: Dialect, coltype: object
    ) -> Callable[[Any], list[float] | None]:
        """Parse pgvector's text form back into a list of floats."""

        def process(value: Any) -> list[float] | None:
            if value is None:
                return None
            body = str(value).strip()[1:-1]
            return [float(v) for v in body.split(",")] if body else []

        return process

# Tenancy: an organisation sits above the entity hierarchy, and a row's
# `org_id` is NULL until its owner is enrolled. NULL never matches NULL — the org
# leg is a SQL predicate everywhere, never a Python comparison of two loaded values.
organisation = Table(
    "organisation",
    metadata,
    Column("org_id", UUID(as_uuid=True), primary_key=True),
    Column("name", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("task_quota_per_year", Integer, nullable=True),
    Column("runs_per_user", Integer, nullable=True),
    UniqueConstraint("name", name="uq_organisation_name"),
    CheckConstraint("task_quota_per_year >= 0", name="ck_organisation_task_quota_nonneg"),
    CheckConstraint("runs_per_user >= 0", name="ck_organisation_runs_nonneg"),
)

app_user = Table(
    "app_user",
    metadata,
    Column("user_id", Text, primary_key=True),  # the token `sub`
    Column("org_id", UUID(as_uuid=True), ForeignKey("organisation.org_id"), nullable=True),
    Column("display_name", Text, nullable=False),  # never falls back to the email
    Column("email", Text, nullable=True),  # ops- and admin-facing only
    Column("is_admin", Boolean, nullable=False, server_default=text("false")),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("is_ops", Boolean, nullable=False, server_default=text("false")),
    Column("invited_at", DateTime(timezone=True), nullable=True),
    Column("task_quota_per_year", Integer, nullable=True),
    Column("runs_per_user", Integer, nullable=True),
    Column("first_signed_in_at", DateTime(timezone=True), nullable=True),
    # Set by deactivate, cleared by reactivate (task 066).
    Column("deactivated_at", DateTime(timezone=True), nullable=True),
    # Product-update opt-out. Only the person sets or clears it, through the
    # unsubscribe link that carries their token; the ops login cannot write either.
    Column("updates_unsubscribed_at", DateTime(timezone=True), nullable=True),
    Column(
        "unsubscribe_token", UUID(as_uuid=True), nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    CheckConstraint("task_quota_per_year >= 0", name="ck_app_user_task_quota_nonneg"),
    CheckConstraint("runs_per_user >= 0", name="ck_app_user_runs_nonneg"),
    UniqueConstraint("unsubscribe_token", name="uq_app_user_unsubscribe_token"),
)

# Durable audit records for writes made through the isolated ops service.
ops_action = Table(
    "ops_action",
    metadata,
    Column("action_id", UUID(as_uuid=True), primary_key=True),
    Column("at", DateTime(timezone=True), nullable=False),
    Column("actor_user_id", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("target", Text, nullable=True),
    Column("outcome", Text, nullable=False),
    Index("ix_ops_action_actor_action_at", "actor_user_id", "action", "at"),
    Index("ix_ops_action_target", "target"),
)

# Exact, lower-case email domains approved for self-signup to an organisation.
organisation_domain = Table(
    "organisation_domain",
    metadata,
    Column("domain", Text, primary_key=True),
    Column("org_id", UUID(as_uuid=True), ForeignKey("organisation.org_id"), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # Off: the domain stays listed, and the sweep gives its addresses no account.
    Column("enabled", Boolean, nullable=False, server_default=text("true")),
    CheckConstraint("domain = lower(domain)", name="ck_organisation_domain_lower"),
)

# An operator's on or off for the whole self-signup sweep. One row at most; no
# row means the configured value (`Settings.self_signup_enabled`) applies.
self_signup_setting = Table(
    "self_signup_setting",
    metadata,
    Column("only_row", Boolean, primary_key=True, server_default=text("true")),
    Column("enabled", Boolean, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("only_row", name="ck_self_signup_setting_only_row"),
)

# Named groups of people for pilots and research.
# A label, separate from the organisation: one person may be in several.
cohort = Table(
    "cohort",
    metadata,
    Column("cohort_id", UUID(as_uuid=True), primary_key=True),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=True),
    Column("starts_on", Date, nullable=True),
    Column("ends_on", Date, nullable=True),
    Column("links", ARRAY(Text), nullable=False, server_default=text("'{}'")),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("task_quota_per_year", Integer, nullable=True),
    Column("runs_per_user", Integer, nullable=True),
    UniqueConstraint("name", name="uq_cohort_name"),
    CheckConstraint("task_quota_per_year >= 0", name="ck_cohort_task_quota_nonneg"),
    CheckConstraint("runs_per_user >= 0", name="ck_cohort_runs_nonneg"),
    CheckConstraint(
        "starts_on IS NULL OR ends_on IS NULL OR ends_on >= starts_on",
        name="ck_cohort_dates_ordered",
    ),
)

cohort_member = Table(
    "cohort_member",
    metadata,
    Column(
        "cohort_id", UUID(as_uuid=True), ForeignKey("cohort.cohort_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "user_id", Text, ForeignKey("app_user.user_id", ondelete="CASCADE"), primary_key=True
    ),
    Column("added_at", DateTime(timezone=True), nullable=False),
    Index("ix_cohort_member_user_id", "user_id"),
)

#: The closed list of feature keys, in their starting order on the New page. A new
#: feature is one more key here and one migration that widens both checks (ADR 0052).
FEATURE_KEYS: tuple[str, ...] = ("evidence_search", "options_scoping", "theory_of_change")
_FEATURE_CHECK = "feature IN ({})".format(", ".join(f"'{key}'" for key in FEATURE_KEYS))

# An operator's on or off for one feature on one person, cohort or organisation.
# No row means the subject inherits. The row goes when its subject is deleted.
feature_access = Table(
    "feature_access",
    metadata,
    Column("feature", Text, nullable=False),
    Column(
        "user_id", Text, ForeignKey("app_user.user_id", ondelete="CASCADE"), nullable=True
    ),
    Column(
        "cohort_id", UUID(as_uuid=True), ForeignKey("cohort.cohort_id", ondelete="CASCADE"),
        nullable=True,
    ),
    Column(
        "org_id", UUID(as_uuid=True), ForeignKey("organisation.org_id", ondelete="CASCADE"),
        nullable=True,
    ),
    Column("enabled", Boolean, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(_FEATURE_CHECK, name="ck_feature_access_feature"),
    CheckConstraint(
        "num_nonnulls(user_id, cohort_id, org_id) = 1", name="ck_feature_access_one_subject"
    ),
    # One row at most for each subject and feature. Subject first, so each index
    # also serves the lookups by subject and the deletes that cascade.
    Index(
        "uq_feature_access_user", "user_id", "feature", unique=True,
        postgresql_where=text("user_id IS NOT NULL"),
    ),
    Index(
        "uq_feature_access_cohort", "cohort_id", "feature", unique=True,
        postgresql_where=text("cohort_id IS NOT NULL"),
    ),
    Index(
        "uq_feature_access_org", "org_id", "feature", unique=True,
        postgresql_where=text("org_id IS NOT NULL"),
    ),
)

# A feature's environment-wide default and its place on the New page. A row exists
# once an operator changed either; a null `enabled` means the starting default from
# the configuration, and a null `position` the order of the code's list.
feature_default = Table(
    "feature_default",
    metadata,
    Column("feature", Text, primary_key=True),
    Column("enabled", Boolean, nullable=True),
    Column("position", Integer, nullable=True),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(_FEATURE_CHECK, name="ck_feature_default_feature"),
)

# One email text an operator sent to account holders from the ops pages.
announcement = Table(
    "announcement",
    metadata,
    Column("announcement_id", UUID(as_uuid=True), primary_key=True),
    Column("kind", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("button_label", Text, nullable=True),
    Column("button_url", Text, nullable=True),
    Column("image_url", Text, nullable=True),
    Column("image_alt", Text, nullable=True),
    # The operator's choice: everyone, or cohort, organisation and user ids.
    Column("audience", JSONB, nullable=False),
    Column("audience_summary", Text, nullable=False),
    Column("sent_by", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(
        "kind IN ('product_update', 'service_notice')", name="ck_announcement_kind"
    ),
    CheckConstraint(
        "(button_label IS NULL) = (button_url IS NULL)", name="ck_announcement_button_pair"
    ),
    CheckConstraint(
        "(image_url IS NULL) = (image_alt IS NULL)", name="ck_announcement_image_pair"
    ),
)

# An unsent announcement that operators share and keep editing. Separate from
# ``announcement``, which stays the insert-only record of what was sent. Unset
# text is an empty string; ``version`` goes up by one on every save, so a save
# made against an older version can be refused.
announcement_draft = Table(
    "announcement_draft",
    metadata,
    Column("draft_id", UUID(as_uuid=True), primary_key=True),
    Column("kind", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("button_label", Text, nullable=False),
    Column("button_url", Text, nullable=False),
    Column("image_url", Text, nullable=False),
    Column("image_alt", Text, nullable=False),
    Column("audience", JSONB, nullable=False),
    Column("version", Integer, nullable=False),
    Column("created_by", Text, nullable=False),
    Column("updated_by", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(
        "kind IN ('product_update', 'service_notice')", name="ck_announcement_draft_kind"
    ),
)

# One person on one announcement, with the address used and the send status.
announcement_recipient = Table(
    "announcement_recipient",
    metadata,
    Column(
        "announcement_id", UUID(as_uuid=True),
        ForeignKey("announcement.announcement_id"), primary_key=True,
    ),
    Column("user_id", Text, ForeignKey("app_user.user_id"), primary_key=True),
    Column("email", Text, nullable=True),
    Column("status", Text, nullable=False),
    Column("reason", Text, nullable=True),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(
        "status IN ('pending', 'sending', 'sent', 'failed', 'left_out')",
        name="ck_announcement_recipient_status",
    ),
    CheckConstraint(
        "reason IS NULL OR status IN ('failed', 'left_out')",
        name="ck_announcement_recipient_reason",
    ),
)

# Invite links: a code that lets a request from one of the link's own email
# domains (``allowed_domains``, listed on the organisation or not) become an
# account in one organisation without an operator. A link is deleted only with
# its organisation, and only once it is revoked and has made no account.
invite_link = Table(
    "invite_link",
    metadata,
    Column("invite_link_id", UUID(as_uuid=True), primary_key=True),
    Column("code", Text, nullable=False),
    Column("label", Text, nullable=False),
    Column("org_id", UUID(as_uuid=True), ForeignKey("organisation.org_id"), nullable=False),
    Column("allowed_domains", ARRAY(Text), nullable=False),
    Column("max_uses", Integer, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("created_by", Text, nullable=False),  # the operator, as ops_action.actor_user_id
    UniqueConstraint("code", name="uq_invite_link_code"),
    CheckConstraint(
        f"code ~ '^[{invite_code.ALPHABET}]{{{invite_code.CODE_LENGTH}}}$'",
        name="ck_invite_link_code_format",
    ),
    CheckConstraint("char_length(label) BETWEEN 1 AND 200", name="ck_invite_link_label_length"),
    CheckConstraint(
        "cardinality(allowed_domains) BETWEEN 1 AND 10", name="ck_invite_link_domain_count"
    ),
    CheckConstraint("max_uses > 0", name="ck_invite_link_max_uses_positive"),
)

invite_link_cohort = Table(
    "invite_link_cohort",
    metadata,
    Column(
        "invite_link_id", UUID(as_uuid=True),
        ForeignKey("invite_link.invite_link_id", ondelete="CASCADE"), primary_key=True,
    ),
    Column(
        "cohort_id", UUID(as_uuid=True), ForeignKey("cohort.cohort_id", ondelete="CASCADE"),
        primary_key=True,
    ),
)

# Splash-page Request-access intake. No FK to app_user — ops enrolment is the
# Cognito on-ramp; this table is a queue for humans, not an identity store.
waitlist_entry = Table(
    "waitlist_entry",
    metadata,
    Column("entry_id", UUID(as_uuid=True), primary_key=True),
    Column("email", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("organisation", Text, nullable=True),
    Column("role_or_reason", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("account_user_id", Text, nullable=True),
    Column("account_created_at", DateTime(timezone=True), nullable=True),
    Column("rejected_at", DateTime(timezone=True), nullable=True),
    Column("invite_code", Text, nullable=True),  # the code the request arrived with
    Column(  # the link the sweep redeemed
        "invite_link_id", UUID(as_uuid=True), ForeignKey("invite_link.invite_link_id"),
        nullable=True,
    ),
    UniqueConstraint("email", name="uq_waitlist_entry_email"),
    Index(
        "ix_waitlist_entry_invite_code", "invite_code",
        postgresql_where=text("invite_code IS NOT NULL"),
    ),
    Index(
        "ix_waitlist_entry_invite_link_id", "invite_link_id",
        postgresql_where=text("invite_link_id IS NOT NULL"),
    ),
)

project = Table(
    "project",
    metadata,
    Column("project_id", UUID(as_uuid=True), primary_key=True),
    Column("owner_user_id", Text, nullable=True),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("org_id", UUID(as_uuid=True), ForeignKey("organisation.org_id"), nullable=True),
    Column("visibility", Text, nullable=False, server_default="private"),
    # When the owner archived it; NULL while in use.
    Column("archived_at", DateTime(timezone=True), nullable=True),
    # The Policy Agent chat (a labs_object id) that made the project to keep its
    # tasks together; NULL for a project a person made.
    Column("chat_id", Text, nullable=True),
    CheckConstraint("visibility IN ('org', 'private')", name="ck_project_visibility"),
    Index("ix_project_org_visibility", "org_id", "visibility"),
    Index("ix_project_chat_id", "chat_id"),
)

project_membership = Table(
    "project_membership",
    metadata,
    Column(
        "project_id",
        UUID(as_uuid=True),
        ForeignKey("project.project_id"),
        primary_key=True,
    ),
    Column(
        "task_id",
        UUID(as_uuid=True),
        ForeignKey("task.task_id"),
        primary_key=True,
    ),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_project_membership_task_id", "task_id"),
)

task = Table(
    "task",
    metadata,
    Column("task_id", UUID(as_uuid=True), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("name", Text, nullable=False),
    Column("question", Text, nullable=True),
    Column("status", Text, nullable=False),  # active|archived
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("archived_at", DateTime(timezone=True), nullable=True),
    Column("owner_user_id", Text, nullable=True),
    Column("org_id", UUID(as_uuid=True), ForeignKey("organisation.org_id"), nullable=True),
    Column("visibility", Text, nullable=False, server_default="private"),
    Column("is_public", Boolean, nullable=False, server_default=text("false")),
    # The kind of work the task does (ADR 0037 decision 1). Written
    # at creation and never changed — turning one task into another is what a
    # ``task_link`` row is for. Every row written before tasks recorded a
    # capability is an Evidence search, which is what the server default backfills.
    Column("capability", Text, nullable=False, server_default="evidence_search"),
    CheckConstraint("status IN ('active', 'archived')", name="ck_task_status"),
    CheckConstraint(
        "capability IN ('evidence_search', 'options_scoping', 'theory_of_change', "
        "'critical_review', 'stakeholder_mapping', 'value_for_money')",
        name="ck_task_capability",
    ),
    CheckConstraint(
        "(status = 'archived') = (archived_at IS NOT NULL)",
        name="ck_task_archived_at",
    ),
    CheckConstraint("visibility IN ('org', 'private')", name="ck_task_visibility"),
    Index("ix_task_org_visibility_status", "org_id", "visibility", "status"),
    # The stream of a person's run statuses finds that person's tasks by it.
    Index("ix_task_owner", "owner_user_id"),
)

artefact = Table(
    "artefact",
    metadata,
    Column("artefact_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("capability_run_id", UUID(as_uuid=True), nullable=True),
    Column("title", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("summary", Text, nullable=True),
    Column("summary_status", Text, nullable=True),
    CheckConstraint(
        "summary_status IN ('pending', 'verified', 'failed')",
        name="ck_artefact_summary_status",
    ),
    UniqueConstraint("artefact_id", "task_id", name="uq_artefact_id_task"),
    ForeignKeyConstraint(
        ["capability_run_id", "task_id"],
        ["capability_run.capability_run_id", "capability_run.task_id"],
        name="fk_artefact_capability_run_task",
        match="SIMPLE",
    ),
    Index("ix_artefact_task_created", "task_id", "created_at"),
)

conversation = Table(
    "conversation",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("kind", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("entry_artefact_id", UUID(as_uuid=True), nullable=True),
    Column("status", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("closed_at", DateTime(timezone=True), nullable=True),
    Column("archived_at", DateTime(timezone=True), nullable=True),
    # The author's `sub`. Nullable because rows written before authors were
    # recorded have none — those belong to the task owner (the legacy disjunct).
    Column("created_by", Text, nullable=True),
    ForeignKeyConstraint(
        ["entry_artefact_id", "task_id"],
        ["artefact.artefact_id", "artefact.task_id"],
        name="fk_conversation_entry_artefact_task",
        match="SIMPLE",
    ),
    CheckConstraint("kind IN ('task_agent', 'chat')", name="ck_conversation_kind"),
    CheckConstraint(
        "status IN ('active', 'closed', 'archived')", name="ck_conversation_status"
    ),
    CheckConstraint(
        "(status = 'archived') = (archived_at IS NOT NULL)",
        name="ck_conversation_archived_at",
    ),
    CheckConstraint(
        "kind = 'chat' OR status <> 'archived'",
        name="ck_conversation_task_agent_never_archived",
    ),
    Index(
        "uq_conversation_one_active_task_agent",
        "task_id",
        unique=True,
        postgresql_where=text("kind = 'task_agent' AND status = 'active'"),
    ),
)

block = Table(
    "block",
    metadata,
    Column("block_id", UUID(as_uuid=True), primary_key=True),
    Column("artefact_id", UUID(as_uuid=True), ForeignKey("artefact.artefact_id"), nullable=False),
    Column("version", Integer, nullable=False, server_default="1"),
    Column("content", Text, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("summary", Text, nullable=True),
    Column("summary_status", Text, nullable=True),
    CheckConstraint(
        "summary_status IN ('pending', 'verified', 'failed')",
        name="ck_block_summary_status",
    ),
    # Deferred: block-lineage key; structured blocks
)

addressable_unit = Table(
    "addressable_unit",
    metadata,
    Column("unit_id", UUID(as_uuid=True), primary_key=True),
    Column("block_id", UUID(as_uuid=True), ForeignKey("block.block_id"), nullable=False),
    Column("unit_type", Text, nullable=False),  # "text_span" this slice
    Column("locator", JSONB, nullable=False),   # e.g. {"start": 0, "end": 42}
    Column("content", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("block_id", "unit_id", name="uq_addressable_unit_block_unit"),
    # Deferred: same_content_as link
)

annotation = Table(
    "annotation",
    metadata,
    Column("annotation_id", UUID(as_uuid=True), primary_key=True),
    Column("block_id", UUID(as_uuid=True), nullable=False),
    Column("unit_id", UUID(as_uuid=True), nullable=False),
    Column("annotation_type", Text, nullable=False),  # "citation" this slice
    Column("payload", JSONB, nullable=False),          # {quote, verification_result}
    Column("created_at", DateTime(timezone=True), nullable=False),
    # Composite FK: (block_id, unit_id) → addressable_unit(block_id, unit_id)
    # so annotation.block_id can never disagree with its unit's block_id.
    ForeignKeyConstraint(
        ["block_id", "unit_id"],
        ["addressable_unit.block_id", "addressable_unit.unit_id"],
        name="fk_annotation_block_unit",
    ),
)

runs = Table(
    "runs",
    metadata,
    Column("run_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("status", Text, nullable=False),  # running → succeeded/failed
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("ended_at", DateTime(timezone=True), nullable=True),
    # NULLABLE — resolved when this run executes within a capability_run walk;
    # the composite FK below binds only once it's set (MATCH SIMPLE, per
    # synthesis_result's optional-reference precedent).
    Column("capability_run_id", UUID(as_uuid=True), nullable=True),
    # The step this attempt ran, and its slot: the walk's n-th planned run of that
    # step. Empty on attempts written before steps recorded them.
    Column("component", Text, nullable=True),
    Column("slot", Integer, nullable=True),
    # The Langfuse trace of this component run, written when its span opens, so
    # that a feedback event can join to the trace. NULL for a run made with
    # tracing off, and for every run made before this column existed.
    Column("trace_id", Text, nullable=True),
    # Composite unique so event_log can FK on (run_id, task_id) and prevent cross-task events.
    UniqueConstraint("run_id", "task_id", name="uq_runs_run_task"),
    # Cross-task FK guard, per the synthesis-result/task-plan
    # precedent: NULL capability_run_id skips the check (MATCH SIMPLE), so the
    # guard binds only once a run is actually attributed to a walk.
    ForeignKeyConstraint(
        ["capability_run_id", "task_id"],
        ["capability_run.capability_run_id", "capability_run.task_id"],
        name="fk_runs_capability_run_task",
    ),
    # Deferred: persisting plan/config on the run (compiled config travels in plan.compiled event)
    Index("ix_runs_capability_run", "capability_run_id"),
)

#: The event types a person's stream of run statuses reads: every event that
#: sets a run's status, and ``run.resumed`` (a run a deploy handed back runs
#: again). The partial index ``ix_event_log_run_status`` holds exactly these
#: rows, so that stream's read uses it (``events.USER_STATUS_EVENTS``).
USER_STATUS_EVENT_TYPES = (
    "run.queued",
    "run.opened",
    "run.parked",
    "run.interrupted",
    "run.finished",
    "continuation.claimed",
    "run.resumed",
)

event_log = Table(
    "event_log",
    metadata,
    Column("event_id", UUID(as_uuid=True), primary_key=True),
    # Nullable for task lifecycle audit events; steering events retain their
    # own non-null attachment invariant at their emission seam.
    Column("run_id", UUID(as_uuid=True), nullable=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("sequence", BigInteger, nullable=False),
    Column("event_type", Text, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("payload", JSONB, nullable=False),
    # Composite FK: event_log(run_id, task_id) → runs(run_id, task_id)
    # Prevents appending a run from task B into task A's audit log.
    ForeignKeyConstraint(
        ["run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_event_log_run_task",
    ),
    # Ordering key: (task_id, sequence) — not occurred_at (ties/clock skew)
    UniqueConstraint("task_id", "sequence", name="uq_event_log_task_sequence"),
    # The stream of a person's run statuses reads each task's recent run status
    # events; the types are ``USER_STATUS_EVENT_TYPES``.
    Index(
        "ix_event_log_run_status",
        "task_id",
        "occurred_at",
        postgresql_where=text(
            "event_type IN (" + ", ".join(f"'{kind}'" for kind in USER_STATUS_EVENT_TYPES) + ")"
        ),
    ),
)

# --- Corpus / source model ---

source_snapshot = Table(
    "source_snapshot",
    metadata,
    Column("source_snapshot_id", UUID(as_uuid=True), primary_key=True),
    Column("content_hash", Text, nullable=False),
    Column("text_basis", Text, nullable=False),    # "full_text" | "abstract_only"
    Column("source_locator", Text, nullable=False),
    Column("metadata", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # The document-store key. body_hash is the SHA-256 of the fetched
    # bytes before parsing; null on envelope snapshots and on full-text snapshots
    # made before the document store existed (their bytes are gone, so they are
    # never reused by key).
    # parse_profile / segmentation_policy name the parser and the chunking rule.
    Column("body_hash", Text, nullable=True),
    Column("parse_profile", Text, nullable=True),
    Column("segmentation_policy", Text, nullable=True),
    # One full-text snapshot per store key (partial: rows without a body hash are
    # exempt). Built CONCURRENTLY by revision a3d8f6c1e2b4.
    Index(
        "uq_source_snapshot_store_key",
        "body_hash", "parse_profile", "segmentation_policy",
        unique=True,
        postgresql_where=text("body_hash IS NOT NULL"),
    ),
    # No task_id — identity is content, not task.
)

task_source_snapshot = Table(
    "task_source_snapshot",
    metadata,
    Column("task_source_snapshot_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column(
        "source_snapshot_id",
        UUID(as_uuid=True),
        ForeignKey("source_snapshot.source_snapshot_id"),
        nullable=False,
    ),
    Column("origin", Text, nullable=False),        # "uploaded" | "acquired"
    Column("run_id", UUID(as_uuid=True), ForeignKey("runs.run_id"), nullable=True),
    Column("ingested_at", DateTime(timezone=True), nullable=False),
    # Full-text attachment: the corpus document keeps its envelope snapshot
    # and gains a nullable link to its immutable full-text snapshot once ingested
    # (ADR 0003). full_text_status describes the fetch pipeline, not text availability
    # (that stays source_snapshot.text_basis); failure is never silent (ADR/contract
    # decision 3 — failure status ⟺ machine-readable reason present).
    Column(
        "full_text_snapshot_id",
        UUID(as_uuid=True),
        ForeignKey("source_snapshot.source_snapshot_id", name="fk_tss_full_text_snapshot"),
        nullable=True,
    ),
    Column("full_text_status", Text, nullable=False, server_default="not_attempted"),
    Column("full_text_error", Text, nullable=True),
    # Per-task breadcrumbs that do not belong in the shared full-text snapshot's
    # metadata. The run that ingested this document for
    # this task, and the address its bytes came from.
    Column("ingested_by_run_id", UUID(as_uuid=True), nullable=True),
    Column("fetched_from", Text, nullable=True),
    # The short card an Options scoping first read writes for this document.
    Column("card", Text, nullable=True),
    UniqueConstraint("task_id", "source_snapshot_id", name="uq_task_source_snapshot"),
    # Composite unique target for source_screening_result FK
    UniqueConstraint("task_source_snapshot_id", "task_id", name="uq_tss_id_task"),
    CheckConstraint(
        # 'queued': handed to the ingest queue, no snapshot and no error yet.
        "full_text_status IN "
        "('not_attempted', 'queued', 'ingested', 'fetch_failed', 'parse_failed')",
        name="ck_tss_full_text_status",
    ),
    CheckConstraint(
        "(full_text_status = 'ingested') = (full_text_snapshot_id IS NOT NULL)",
        name="ck_tss_full_text_consistent",
    ),
    CheckConstraint(
        "(full_text_status IN ('fetch_failed', 'parse_failed')) = (full_text_error IS NOT NULL)",
        name="ck_tss_full_text_error_presence",
    ),
)


def tss_owns_snapshot(snapshot_id: ColumnElement[uuid.UUID] | uuid.UUID) -> ColumnElement[bool]:
    """Return the corpus-ownership predicate for one candidate snapshot id.

    True when ``snapshot_id`` is either the envelope (``source_snapshot_id``)
    or the full-text (``full_text_snapshot_id``) snapshot linked by a
    ``task_source_snapshot`` row — the "does this chunk/snapshot belong to
    this task" predicate, written once for the API layer's call sites.
    ``snapshot_id`` may be a column
    expression (e.g. ``chunk.c.source_snapshot_id``) or a bound scalar — both
    compare correctly against ``task_source_snapshot``'s two snapshot
    columns. Callers still add their own ``task_id`` scoping; this returns
    only the ownership half of the predicate, suitable for a ``.join()``
    on-clause or a ``.where()``.

    Args:
        snapshot_id: The candidate snapshot id/column to test ownership for.

    Returns:
        A SQLAlchemy boolean clause: ``tss.source_snapshot_id == snapshot_id
        OR tss.full_text_snapshot_id == snapshot_id``.
    """
    return (task_source_snapshot.c.source_snapshot_id == snapshot_id) | (
        task_source_snapshot.c.full_text_snapshot_id == snapshot_id
    )


chunk = Table(
    "chunk",
    metadata,
    Column("chunk_id", UUID(as_uuid=True), primary_key=True),
    Column(
        "source_snapshot_id",
        UUID(as_uuid=True),
        ForeignKey("source_snapshot.source_snapshot_id"),
        nullable=False,
    ),
    Column("sequence", Integer, nullable=False),
    Column("content", Text, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("locator", JSONB, nullable=False),
    Column("segmentation_policy", Text, nullable=False),  # mandatory; "manual_v1" this slice
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("source_snapshot_id", "sequence", name="uq_chunk_snapshot_sequence"),
)

citation = Table(
    "citation",
    metadata,
    Column("citation_id", UUID(as_uuid=True), primary_key=True),
    Column(
        "annotation_id",
        UUID(as_uuid=True),
        ForeignKey("annotation.annotation_id"),
        nullable=False,
    ),
    Column("chunk_id", UUID(as_uuid=True), ForeignKey("chunk.chunk_id"), nullable=False),
    Column("quote", Text, nullable=False),
    Column("verification_result", Text, nullable=False),  # "pass" | "fail"
    Column("created_at", DateTime(timezone=True), nullable=False),
)

# --- Screening model ---

evidence_scope = Table(
    "evidence_scope",
    metadata,
    Column("evidence_scope_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("intent", Text, nullable=False),
    Column("context", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # What this intent record is for (ADR 0037 decision 4). NULL on every row
    # written before options scoping and on every Evidence search record: an
    # Evidence search plan has exactly one scope; options scoping makes several.
    Column("purpose", Text, nullable=True),
    # The plan VERSION this record belongs to (``plan_version`` alone
    # is a weak pointer, and ``plan.evidence_scope_id`` only says which record
    # the plan row points back at). Composite with ``task_id`` so a record can
    # never name a plan of a different task.
    Column("plan_id", UUID(as_uuid=True), nullable=True),
    # Composite unique target for source_screening_result FK
    UniqueConstraint("evidence_scope_id", "task_id", name="uq_evidence_scope_id_task"),
    CheckConstraint(
        "purpose IN ('baseline', 'longlist', 'variant', 'targeted', 'shortlist', 'toc', "
        "'assessment')",
        name="ck_scope_purpose",
    ),
    # MATCH SIMPLE, per the ``plan.evidence_scope_id`` precedent above it: a
    # NULL ``plan_id`` skips the check, so the guard binds only once set.
    ForeignKeyConstraint(
        ["plan_id", "task_id"],
        ["plan.plan_id", "plan.task_id"],
        name="fk_scope_plan_task",
        match="SIMPLE",
    ),
)

source_screening_result = Table(
    "source_screening_result",
    metadata,
    Column("source_screening_result_id", UUID(as_uuid=True), primary_key=True),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=False),
    Column("task_source_snapshot_id", UUID(as_uuid=True), nullable=False),
    Column("task_id", UUID(as_uuid=True), nullable=False),
    Column("screened_by_run_id", UUID(as_uuid=True), nullable=False),
    Column("status", Text, nullable=False),
    Column("screen_basis", Text, nullable=True),
    Column("screen_decision_confidence", Float, nullable=True),
    # Stage provenance: 1 = envelope screen, 2 = full-text
    # screen. Effective result = highest-stage non-failed row per (scope, source) —
    # a READ rule (the effective-screen helper), never a storage rule: stage-1 rows
    # are never mutated by a stage-2 pass.
    Column("screen_stage", Integer, nullable=False, server_default="1"),
    # Generation supersession: criteria-changed re-screen
    # writes fresh rows at generation = max+1; old rows are never mutated. The
    # effective-screen read rule orders generation DESC, stage DESC.
    Column("screen_generation", Integer, nullable=False, server_default="0"),
    Column("screened_at", DateTime(timezone=True), nullable=False),
    # Cross-task FK guards: all three parents must share the same task_id
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_ssr_scope_task",
    ),
    ForeignKeyConstraint(
        ["task_source_snapshot_id", "task_id"],
        [
            "task_source_snapshot.task_source_snapshot_id",
            "task_source_snapshot.task_id",
        ],
        name="fk_ssr_tss_task",
    ),
    ForeignKeyConstraint(
        ["screened_by_run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_ssr_run_task",
    ),
    # Partial unique: at most
    # one NON-FAILED row per (scope, source, stage, generation) — failed rows
    # are attempt history and never block retry; a re-screen's fresh generation coexists with prior
    # generations rather than colliding with them.
    Index(
        "uq_ssr_scope_source_stage",
        "evidence_scope_id", "task_source_snapshot_id", "screen_stage",
        "screen_generation",
        unique=True,
        postgresql_where=text("status != 'failed'"),
    ),
    # 'excluded_retracted': a retracted
    # document (OpenAlex is_retracted) is excluded at screening as policy, a
    # distinct terminal status never conflated with a 'not_relevant'
    # relevance verdict.
    CheckConstraint(
        "status IN ('relevant', 'not_relevant', 'failed', 'excluded_retracted')",
        name="ck_ssr_status",
    ),
    CheckConstraint(
        "screen_basis IS NULL"
        " OR screen_basis IN ('title_abstract', 'title_only', 'full_text')",
        name="ck_ssr_basis",
    ),
    CheckConstraint("screen_stage IN (1, 2)", name="ck_ssr_stage"),
    CheckConstraint("screen_generation >= 0", name="ck_ssr_generation_nonneg"),
    CheckConstraint(
        "screen_decision_confidence IS NULL"
        " OR (screen_decision_confidence >= 0.0 AND screen_decision_confidence <= 1.0)",
        name="ck_ssr_confidence_range",
    ),
    CheckConstraint(
        "status = 'failed'"
        " OR (screen_basis IS NOT NULL AND screen_decision_confidence IS NOT NULL)",
        name="ck_ssr_non_null_when_decided",
    ),
    CheckConstraint(
        "status != 'failed' OR (screen_basis IS NULL AND screen_decision_confidence IS NULL)",
        name="ck_ssr_null_when_failed",
    ),
    Index("ix_ssr_scope_status", "evidence_scope_id", "status"),
    # Matches the effective-screen window's partition key, task
    # first, so a caller's task filter reads one task's rows (migration b1e7c3a9d5f2).
    Index(
        "ix_ssr_task_scope_snapshot",
        "task_id", "evidence_scope_id", "task_source_snapshot_id",
    ),
)

# --- Classification model ---

EVIDENCE_TYPES: tuple[str, ...] = (
    "Systematic Review and Meta-Analysis",
    "RCTs and Quasi-Experimental Studies",
    "Observational Research Studies",
    "Modelling & Simulation",
    "Policy Syntheses & Guidance Documents",
    "Qualitative & Contextual Evidence",
    "Expert Opinion and Commentary",
    "Other (Non-evidence documents)",
    "Unknown / Insufficient information",
)
_EVIDENCE_TYPES_SQL_LIST = ", ".join(f"'{t}'" for t in EVIDENCE_TYPES)

source_classification_result = Table(
    "source_classification_result",
    metadata,
    Column("source_classification_result_id", UUID(as_uuid=True), primary_key=True),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=False),
    Column("task_source_snapshot_id", UUID(as_uuid=True), nullable=False),
    Column("task_id", UUID(as_uuid=True), nullable=False),
    Column("classified_by_run_id", UUID(as_uuid=True), nullable=False),
    Column("primary_evidence_type", Text, nullable=False),
    Column("classified_at", DateTime(timezone=True), nullable=False),
    # Cross-task FK guards: all three parents must share the same task_id
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_scr_scope_task",
    ),
    ForeignKeyConstraint(
        ["task_source_snapshot_id", "task_id"],
        [
            "task_source_snapshot.task_source_snapshot_id",
            "task_source_snapshot.task_id",
        ],
        name="fk_scr_tss_task",
    ),
    ForeignKeyConstraint(
        ["classified_by_run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_scr_run_task",
    ),
    UniqueConstraint(
        "evidence_scope_id", "task_source_snapshot_id",
        name="uq_scr_scope_source",
    ),
    # source_tag is the single tag home.
    # Safe only because EVIDENCE_TYPES is a fixed, developer-controlled tuple (no user input,
    # no apostrophe-escaping) — never build a CHECK constraint this way from runtime data.
    CheckConstraint(
        f"primary_evidence_type IN ({_EVIDENCE_TYPES_SQL_LIST})",
        name="ck_scr_primary_evidence_type",
    ),
    Index("ix_scr_scope_type", "evidence_scope_id", "primary_evidence_type"),
)

# --- Appraisal model ---

source_appraisal_result = Table(
    "source_appraisal_result",
    metadata,
    Column("source_appraisal_result_id", UUID(as_uuid=True), primary_key=True),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=False),
    Column("task_source_snapshot_id", UUID(as_uuid=True), nullable=False),
    Column("task_id", UUID(as_uuid=True), nullable=False),
    Column("appraised_by_run_id", UUID(as_uuid=True), nullable=False),
    # 1..5, 5 = strongest (v2 rating); NULL only on an Unrated row.
    Column("quality_score", SmallInteger, nullable=True),
    # True for a document the classifier typed Unknown or Other (Non-evidence): it is
    # appraised as "Unrated", has no score, and is citable.
    Column("unrated", Boolean, nullable=False, server_default=text("false")),
    Column("rubric_version", Text, nullable=False),  # provenance travels with each appraisal
    Column("appraised_at", DateTime(timezone=True), nullable=False),
    # Cross-task FK guards: all three parents must share the same task_id.
    # Deliberately no FK to source_classification_result — the "only classified rows are
    # appraised" invariant lives in the read path (appraise_sources selects from it);
    # a FK would harden the schema against the recorded re-run relaxation seams
    # (see docs/deferred.md).
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_sar_scope_task",
    ),
    ForeignKeyConstraint(
        ["task_source_snapshot_id", "task_id"],
        [
            "task_source_snapshot.task_source_snapshot_id",
            "task_source_snapshot.task_id",
        ],
        name="fk_sar_tss_task",
    ),
    ForeignKeyConstraint(
        ["appraised_by_run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_sar_run_task",
    ),
    UniqueConstraint(
        "evidence_scope_id", "task_source_snapshot_id",
        name="uq_sar_scope_source",
    ),
    CheckConstraint("quality_score BETWEEN 1 AND 5", name="ck_sar_quality_score"),
    CheckConstraint(
        "(unrated AND quality_score IS NULL) OR (NOT unrated AND quality_score IS NOT NULL)",
        name="ck_sar_unrated_consistent",
    ),
    Index("ix_sar_scope_score", "evidence_scope_id", "quality_score"),
    Index("ix_sar_task_source", "task_id", "task_source_snapshot_id"),
)

# --- Acquisition model ---

search_coverage_record = Table(
    "search_coverage_record",
    metadata,
    Column("search_coverage_record_id", UUID(as_uuid=True), primary_key=True),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=False),
    Column("task_id", UUID(as_uuid=True), nullable=False),  # denormalized; cross-task guard
    Column("acquired_by_run_id", UUID(as_uuid=True), nullable=False),
    # [{"backend": ..., "trust_class": ..., "mode": ...}, ...] — the search-space boundary
    Column("backends", JSONB, nullable=False),
    Column("scope_filters", JSONB, nullable=False),  # v3.0: {} (no filters); shape reserved
    Column("stop_condition", Text, nullable=False),
    Column("adequacy_verdict", Text, nullable=False),
    Column("verdict_origin", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_scov_scope_task",
    ),
    ForeignKeyConstraint(
        ["acquired_by_run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_scov_run_task",
    ),
    UniqueConstraint("acquired_by_run_id", name="uq_scov_run"),  # one record per acquire run
    # 'saturated' deliberately absent — saturation-based stopping is a deferred seam (spec).
    # The deep loop's stops (short_circuit =
    # discovery-rate collapse within one run; budget_exhausted covers every budget
    # incl. the round cap; target_reached = confident-relevant target met).
    # The honest stop-grain pair: 'completed'
    # (a clean, unforced completion — acquire's default) and 'wall_clock_exceeded'
    # (the rapid/standard fan-out's own wall-clock breach). 'breadth_truncated' is
    # retained only for rows written before 'completed' replaced it as acquire's
    # default — acquire no longer writes it.
    CheckConstraint(
        "stop_condition IN ('breadth_truncated', 're_searched_still_thin', 'error',"
        " 'short_circuit', 'budget_exhausted', 'target_reached', 'completed',"
        " 'wall_clock_exceeded')",
        name="ck_scov_stop_condition",
    ),
    CheckConstraint(
        "adequacy_verdict IN ('adequate', 'inadequate')",
        name="ck_scov_verdict",
    ),
    CheckConstraint(
        "verdict_origin IN ('model', 'human')",
        name="ck_scov_verdict_origin",
    ),
    CheckConstraint("jsonb_typeof(backends) = 'array'", name="ck_scov_backends_array"),
    CheckConstraint("jsonb_typeof(scope_filters) = 'object'", name="ck_scov_filters_object"),
    Index("ix_scov_task_scope", "task_id", "evidence_scope_id"),
)

# --- Characterise model ---

chunk_embedding = Table(
    "chunk_embedding",
    metadata,
    Column("chunk_embedding_id", UUID(as_uuid=True), primary_key=True),
    Column("chunk_id", UUID(as_uuid=True), ForeignKey("chunk.chunk_id"), nullable=False),
    Column("embedding_profile", Text, nullable=False),  # e.g. "openai_text_embedding_3_small_v1"
    Column("unit_policy", Text, nullable=False),        # e.g. "embedding_unit_policy_v1"
    Column("unit_index", Integer, nullable=False),
    Column("unit_locator", JSONB, nullable=False),      # char offsets into the canonical chunk
    # The vector in pgvector's binary column (float32), validated in
    # code before the write (list, 1,536 dims, finite floats), and the unit's
    # distinct words (core.tokens, sorted) for the word-overlap score. The JSON
    # ``vector`` column these replaced was dropped by revision 0914321f8de4, which
    # first checks that every row has an embedding; nullable only by history.
    Column("embedding", Vector(1536), nullable=True),
    Column("tokens", ARRAY(Text), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint(
        "chunk_id", "embedding_profile", "unit_policy", "unit_index",
        name="uq_chunk_embedding_unit",
    ),
    Index("ix_chunk_embedding_tokens", "tokens", postgresql_using="gin"),
)

characterisation_result = Table(
    "characterisation_result",
    metadata,
    Column("characterisation_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=False),
    Column("run_id", UUID(as_uuid=True), nullable=False),
    # Required keys (test-asserted): prompt_version, discovery_model, assignment_model,
    # batch_size, retry counts.
    Column("grouping_provenance", JSONB, nullable=False),
    Column("coverage", JSONB, nullable=False),
    # Theme names, descriptions, member ids, sizes, the unclustered set — run-local by
    # design (capability.md): memberships never promote to canonical corpus state.
    Column("themes", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # Cross-task FK guards, per the screening-result precedent.
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_char_scope_task",
    ),
    ForeignKeyConstraint(
        ["run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_char_run_task",
    ),
    UniqueConstraint("evidence_scope_id", "run_id", name="uq_char_scope_run"),
    Index("ix_char_task_run", "task_id", "run_id"),
)

# --- Select model ---

SELECTION_STRATEGIES: tuple[str, ...] = ("coverage_stratified_v1", "llm_rerank_v1")
_SELECTION_STRATEGIES_SQL_LIST = ", ".join(f"'{s}'" for s in SELECTION_STRATEGIES)

selection_result = Table(
    "selection_result",
    metadata,
    Column("selection_result_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=False),
    Column("run_id", UUID(as_uuid=True), nullable=False),
    Column("strategy", Text, nullable=False),
    Column("budget", Integer, nullable=False),
    # Required keys (test-asserted): strategy version, executed directive + source,
    # effective weights, signal availability; under llm_rerank_v1 additionally
    # prompt_version, model, batch_size, retry/fallback counts.
    Column("selection_provenance", JSONB, nullable=False),
    # Per doc: tss id, stratum, signal scores (+ llm score/reason where ranked),
    # text_basis, reason (must_include | breadth_floor | ranked).
    Column("selected", JSONB, nullable=False),
    # Per stratum: counts by reason class + notable flagged exclusions;
    # base-ladder counts incl. non_evidence. not_selected stays derivable
    # coverage state — never a doc-level status column.
    Column("excluded", JSONB, nullable=False),
    Column("flags", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # Cross-task FK guards, per the characterisation-result precedent.
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_selr_scope_task",
    ),
    ForeignKeyConstraint(
        ["run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_selr_run_task",
    ),
    # Run-local by design: same-run re-execution is a loud error, retry = new run.
    UniqueConstraint("evidence_scope_id", "run_id", name="uq_selr_scope_run"),
    CheckConstraint(
        f"strategy IN ({_SELECTION_STRATEGIES_SQL_LIST})",
        name="ck_selr_strategy",
    ),
    CheckConstraint("budget > 0", name="ck_selr_budget_positive"),
)

# Tag types; writers import them via policy_atlas.core.tags.
TOPIC_THEME = "topic_theme"
# Classify's open methodological/structural tag proposals.
METHODOLOGICAL_STRUCTURAL = "methodological_structural"

source_tag = Table(
    "source_tag",
    metadata,
    Column("source_tag_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("task_source_snapshot_id", UUID(as_uuid=True), nullable=False),
    Column("tag", Text, nullable=False),
    Column("tag_type", Text, nullable=False),
    # Assertion provenance: provider-curated ("openalex", "overton"), provider-LLM
    # ("overton_llm") and own-capability ("characterise") assertions never mix —
    # the same tag from two asserters is two rows (corroboration, not duplication).
    Column("asserted_by", Text, nullable=False),
    Column("created_by_run_id", UUID(as_uuid=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("theme_id", UUID(as_uuid=True), nullable=True),
    ForeignKeyConstraint(
        ["task_source_snapshot_id", "task_id"],
        [
            "task_source_snapshot.task_source_snapshot_id",
            "task_source_snapshot.task_id",
        ],
        name="fk_stag_tss_task",
    ),
    ForeignKeyConstraint(
        ["created_by_run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_stag_run_task",
    ),
    UniqueConstraint(
        "task_source_snapshot_id", "tag_type", "tag", "asserted_by",
        name="uq_source_tag_assertion",
    ),
    CheckConstraint(
        f"tag_type IN ('{TOPIC_THEME}', '{METHODOLOGICAL_STRUCTURAL}')",
        name="ck_stag_tag_type",
    ),
    Index("ix_stag_task_theme", "task_id", "theme_id"),
)

# Shared bound for untrusted scope-context directive strings (select's selection
# directive, group's grouping directive) — each parser fails closed above it.
# Hoisted from select.py: the bound is cross-component, not select's.
DIRECTIVE_STRING_MAX = 200

# --- Extract / findings layer ---

EXTRACTION_STATUSES: tuple[str, ...] = ("extracted", "no_findings", "extraction_failed")
EXTRACTION_BASES: tuple[str, ...] = ("full_text", "abstract_only")
EFFECT_DIRECTIONS: tuple[str, ...] = ("increase", "decrease", "no_effect", "mixed", "unclear")
EFFECT_BASES: tuple[str, ...] = ("observed", "modelled")
ESTIMATE_LEVELS: tuple[str, ...] = ("study", "pooled", "claim")
CAUSALITY_BY_DESIGN: tuple[str, ...] = (
    "attributable",
    "plausibly_causal",
    "associational",
    "descriptive",
)
CONTEXT_TYPES: tuple[str, ...] = (
    "mechanism",
    "barrier",
    "enabler",
    "implementation_condition",
    "delivery_process",
    "adaptation",
    "fidelity",
)
CLAIM_LEVELS: tuple[str, ...] = ("study", "pooled")
CLAIM_BASES: tuple[str, ...] = ("studied", "author_assertion", "cited_theory")
CONTEXT_LEVELS: tuple[str, ...] = ("system", "organisation", "provider", "recipient")

_EXTRACTION_STATUSES_SQL = ", ".join(f"'{s}'" for s in EXTRACTION_STATUSES)
_EXTRACTION_BASES_SQL = ", ".join(f"'{b}'" for b in EXTRACTION_BASES)
_EFFECT_DIRECTIONS_SQL = ", ".join(f"'{d}'" for d in EFFECT_DIRECTIONS)
_EFFECT_BASES_SQL = ", ".join(f"'{b}'" for b in EFFECT_BASES)
_ESTIMATE_LEVELS_SQL = ", ".join(f"'{lv}'" for lv in ESTIMATE_LEVELS)
_CAUSALITY_SQL = ", ".join(f"'{c}'" for c in CAUSALITY_BY_DESIGN)
_CONTEXT_TYPES_SQL = ", ".join(f"'{t}'" for t in CONTEXT_TYPES)
_CLAIM_LEVELS_SQL = ", ".join(f"'{lv}'" for lv in CLAIM_LEVELS)
_CLAIM_BASES_SQL = ", ".join(f"'{b}'" for b in CLAIM_BASES)
_CONTEXT_LEVELS_SQL = ", ".join(f"'{lv}'" for lv in CONTEXT_LEVELS)
# Keep this schema literal in sync with iof_prompt.UNCLASSIFIED_EVIDENCE_TYPE;
# schema.py deliberately does not import prompt modules.
_SER_UNCLASSIFIED_EVIDENCE_TYPE = "Unclassified"
_SER_EVIDENCE_TYPES_SQL_LIST = ", ".join(
    f"'{t}'" for t in (*EVIDENCE_TYPES, _SER_UNCLASSIFIED_EVIDENCE_TYPE)
)

# The two memo (success) states — a failed attempt inserts freely as attempt
# history and never satisfies or blocks the memo lookup.
MEMO_STATUSES: tuple[str, ...] = ("extracted", "no_findings")
_MEMO_WHERE_SQL = "status IN ('extracted', 'no_findings')"

source_extraction_record = Table(
    "source_extraction_record",
    metadata,
    Column("extraction_record_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    # The extracted snapshot: the selected tss's full_text_snapshot_id (basis
    # full_text) or its envelope snapshot (basis abstract_only). source_snapshot
    # is content-keyed/shared, so the cross-task guard rides the tss link.
    Column(
        "source_snapshot_id",
        UUID(as_uuid=True),
        ForeignKey("source_snapshot.source_snapshot_id"),
        nullable=False,
    ),
    Column("task_source_snapshot_id", UUID(as_uuid=True), nullable=False),
    Column("extraction_fingerprint", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("basis", Text, nullable=False),
    # Extraction-call provenance: the evidence type actually sent to the prompt.
    # NULL means no prompt call was attempted; consumers keep reading the live
    # classification, and the two values may legitimately diverge.
    Column("primary_evidence_type", Text, nullable=True),
    Column("error", Text, nullable=True),  # reason-coded on failure
    Column("finding_count", Integer, nullable=False, server_default="0"),
    Column("run_id", UUID(as_uuid=True), nullable=False),  # creating run; assertion provenance
    Column("created_at", DateTime(timezone=True), nullable=False),
    # Cross-task FK guards, per the screening-result precedent.
    ForeignKeyConstraint(
        ["run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_ser_run_task",
    ),
    ForeignKeyConstraint(
        ["task_source_snapshot_id", "task_id"],
        [
            "task_source_snapshot.task_source_snapshot_id",
            "task_source_snapshot.task_id",
        ],
        name="fk_ser_tss_task",
    ),
    # Composite unique target for the finding table's cross-task FK guard
    # (the uq_tss_id_task / uq_runs_run_task parent pattern).
    UniqueConstraint("extraction_record_id", "task_id", name="uq_ser_id_task"),
    # The memo key: partial unique over the two success states only, so a failed
    # attempt never blocks its own retry.
    Index(
        "uq_ser_memo",
        "task_id",
        "source_snapshot_id",
        "extraction_fingerprint",
        unique=True,
        postgresql_where=text(_MEMO_WHERE_SQL),
    ),
    CheckConstraint(f"status IN ({_EXTRACTION_STATUSES_SQL})", name="ck_ser_status"),
    CheckConstraint(f"basis IN ({_EXTRACTION_BASES_SQL})", name="ck_ser_basis"),
    CheckConstraint(
        f"primary_evidence_type IS NULL OR primary_evidence_type IN "
        f"({_SER_EVIDENCE_TYPES_SQL_LIST})",
        name="ck_ser_evidence_type",
    ),
    # Failure is never silent: failed ⟺ reason-coded (the tss full-text precedent).
    CheckConstraint(
        "(status = 'extraction_failed') = (error IS NOT NULL)",
        name="ck_ser_error_presence",
    ),
)

intervention_outcome_finding = Table(
    "intervention_outcome_finding",
    metadata,
    Column("finding_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("extraction_record_id", UUID(as_uuid=True), nullable=False),
    # Source-named references — never canonical entities (data-model findings layer).
    Column("intervention", Text, nullable=False),
    Column("outcome", Text, nullable=False),  # base measure only; qualifiers are stratum
    # Who or what the intervention was delivered to.
    Column("unit", Text, nullable=True),
    Column("setting", Text, nullable=True),
    Column("comparator", Text, nullable=True),
    Column("effect_direction", Text, nullable=False),  # a reported null result is a finding
    Column("estimate_level", Text, nullable=True),
    Column("study_design", Text, nullable=True),
    Column("study_geography", Text, nullable=True),
    # Canonical sorted array of {type, value}; closed type vocabulary.
    Column("stratum_qualifiers", JSONB, nullable=False),
    # Reported values only: effect size + type, CI/SE, p-value, N, k, I², τ².
    Column("statistics", JSONB, nullable=False),
    Column("causality_by_design", Text, nullable=True),
    Column("effect_basis", Text, nullable=True),
    Column("is_primary", Boolean, nullable=True),
    Column("is_prevalence_only", Boolean, nullable=True),
    # Per absent nullable field: not_extracted | unclear | not_applicable.
    Column("field_coverage", JSONB, nullable=False),
    # Anchors: chunk_id (NULL for abstract basis) · verbatim quote · match status ·
    # raw char interval when verified.
    Column("grounding", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["extraction_record_id", "task_id"],
        [
            "source_extraction_record.extraction_record_id",
            "source_extraction_record.task_id",
        ],
        name="fk_iof_record_task",
    ),
    CheckConstraint(f"effect_direction IN ({_EFFECT_DIRECTIONS_SQL})", name="ck_iof_direction"),
    CheckConstraint(
        f"estimate_level IS NULL OR estimate_level IN ({_ESTIMATE_LEVELS_SQL})",
        name="ck_iof_estimate_level",
    ),
    CheckConstraint(
        f"causality_by_design IS NULL OR causality_by_design IN ({_CAUSALITY_SQL})",
        name="ck_iof_causality",
    ),
    CheckConstraint(
        f"effect_basis IS NULL OR effect_basis IN ({_EFFECT_BASES_SQL})",
        name="ck_iof_effect_basis",
    ),
    CheckConstraint("jsonb_typeof(stratum_qualifiers) = 'array'", name="ck_iof_strata_array"),
    CheckConstraint("jsonb_typeof(grounding) = 'array'", name="ck_iof_grounding_array"),
    Index("ix_iof_record", "extraction_record_id"),
    Index("ix_iof_task_record", "task_id", "extraction_record_id"),
    Index("ix_iof_task_created", "task_id", "created_at", "finding_id"),
)

implementation_context_finding = Table(
    "implementation_context_finding",
    metadata,
    Column("finding_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("extraction_record_id", UUID(as_uuid=True), nullable=False),
    # One implementation-context claim about a named intervention, grounded in one source.
    Column("context_type", Text, nullable=False),
    Column("claim", Text, nullable=False),
    Column("context_label", Text, nullable=True),
    # Source-named references — shared meaning with IOF; requiredness is per schema.
    Column("intervention", Text, nullable=False),
    Column("outcome", Text, nullable=True),
    Column("unit", Text, nullable=True),
    Column("setting", Text, nullable=True),
    Column("study_geography", Text, nullable=True),
    Column("study_design", Text, nullable=True),
    Column("claim_level", Text, nullable=True),
    Column("claim_basis", Text, nullable=True),
    Column("level", Text, nullable=True),
    Column("resource_requirements", Text, nullable=True),
    Column("workforce_requirements", Text, nullable=True),
    # Per absent nullable field: not_extracted.
    Column("field_coverage", JSONB, nullable=False),
    # Anchors: same qv_v1 grounding payload shape as IOF.
    Column("grounding", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["extraction_record_id", "task_id"],
        [
            "source_extraction_record.extraction_record_id",
            "source_extraction_record.task_id",
        ],
        name="fk_icf_record_task",
    ),
    CheckConstraint(f"context_type IN ({_CONTEXT_TYPES_SQL})", name="ck_icf_context_type"),
    CheckConstraint(
        f"claim_level IS NULL OR claim_level IN ({_CLAIM_LEVELS_SQL})",
        name="ck_icf_claim_level",
    ),
    CheckConstraint(
        f"claim_basis IS NULL OR claim_basis IN ({_CLAIM_BASES_SQL})",
        name="ck_icf_claim_basis",
    ),
    CheckConstraint(
        f"level IS NULL OR level IN ({_CONTEXT_LEVELS_SQL})",
        name="ck_icf_level",
    ),
    CheckConstraint("jsonb_typeof(grounding) = 'array'", name="ck_icf_grounding_array"),
    Index("ix_icf_record", "extraction_record_id"),
    Index("ix_icf_task_record", "task_id", "extraction_record_id"),
    Index("ix_icf_task_created", "task_id", "created_at", "finding_id"),
)

# --- The options-scoping intervention profile (ADR 0039 decision 6) ---
#
# One row per intervention a document's abstract covers, with the role the
# abstract gives it. Not a finding of effect: a mention is not support. The
# shared reference columns match the IOF/ICF tables so the record joins
# ``finding_reference_union`` as its third branch without NULL aliases.

#: What an abstract does with an intervention.
#: ``comparator`` records never count as option membership; role sorts and
#: describes, it never excludes.
INTERVENTION_ROLES: tuple[str, ...] = (
    "evaluated",
    "described",
    "recommended",
    "comparator",
    "mentioned",
)
_INTERVENTION_ROLES_SQL = ", ".join(f"'{r}'" for r in INTERVENTION_ROLES)

#: How a record's unit stands to the plan's target unit:
#: the target unit itself, a wider or adjacent unit, or neither. Null
#: means "not tagged" (a record profiled before the tagging context existed).
UNIT_TAGS: tuple[str, ...] = ("on_target", "adjacent", "other")
_UNIT_TAGS_SQL = ", ".join(f"'{t}'" for t in UNIT_TAGS)

#: Whether a record names the plan's object of change, an option, or neither
#: . Null means "not tagged".
OBJECT_TAGS: tuple[str, ...] = ("plan_object", "option", "neither")
_OBJECT_TAGS_SQL = ", ".join(f"'{t}'" for t in OBJECT_TAGS)

intervention_profile_record = Table(
    "intervention_profile_record",
    metadata,
    Column("record_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("extraction_record_id", UUID(as_uuid=True), nullable=False),
    # Source-named references — never canonical entities (data-model findings layer).
    Column("intervention", Text, nullable=False),
    Column("role", Text, nullable=False),
    # The stated design features, as a JSON array of strings.
    Column("design_features", JSONB, nullable=False),
    Column("is_bundle", Boolean, nullable=False, server_default=text("false")),
    # The bundle's parts when ``is_bundle``, as a JSON array.
    Column("components", JSONB, nullable=False),
    Column("outcome", Text, nullable=True),
    Column("unit", Text, nullable=True),
    Column("setting", Text, nullable=True),
    Column("study_geography", Text, nullable=True),
    Column("study_design", Text, nullable=True),
    # The programme's own name and the countries of the stated place;
    # null on a record written before that revision.
    Column("programme_name", Text, nullable=True),
    Column("study_country", Text, nullable=True),
    # Document level, carried on each record: the abstract covers no intervention.
    Column("covers_no_intervention", Boolean, nullable=False, server_default=text("false")),
    # The plan-relative tags: null is "not tagged".
    # ``outcome_tag`` is free text — a plan outcome's text, or ``other``.
    Column("unit_tag", Text, nullable=True),
    Column("outcome_tag", Text, nullable=True),
    Column("object_tag", Text, nullable=True),
    Column("field_coverage", JSONB, nullable=False),
    # Anchors: the qv_v1 grounding payload shape the IOF/ICF rows use.
    Column("grounding", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["extraction_record_id", "task_id"],
        [
            "source_extraction_record.extraction_record_id",
            "source_extraction_record.task_id",
        ],
        name="fk_ipr_record_task",
    ),
    CheckConstraint(f"role IN ({_INTERVENTION_ROLES_SQL})", name="ck_ipr_role"),
    CheckConstraint(
        f"unit_tag IS NULL OR unit_tag IN ({_UNIT_TAGS_SQL})",
        name="ck_ipr_unit_tag",
    ),
    CheckConstraint(
        f"object_tag IS NULL OR object_tag IN ({_OBJECT_TAGS_SQL})",
        name="ck_ipr_object_tag",
    ),
    CheckConstraint("jsonb_typeof(design_features) = 'array'", name="ck_ipr_design_features_array"),
    CheckConstraint("jsonb_typeof(components) = 'array'", name="ck_ipr_components_array"),
    CheckConstraint("jsonb_typeof(grounding) = 'array'", name="ck_ipr_grounding_array"),
    Index("ix_ipr_record", "extraction_record_id"),
    Index("ix_ipr_task_record", "task_id", "extraction_record_id"),
)

#: The union view of the three finding tables: the alembic
#: revisions create it, each with its own frozen definition.
finding_reference_union = Table(
    "finding_reference_union",
    metadata,
    Column("finding_id", UUID(as_uuid=True)),
    Column("kind", Text),
    Column("extraction_record_id", UUID(as_uuid=True)),
    Column("task_id", UUID(as_uuid=True)),
    Column("intervention", Text),
    Column("outcome", Text),
    Column("unit", Text),
    Column("setting", Text),
    Column("study_geography", Text),
    Column("study_design", Text),
)

extraction_result = Table(
    "extraction_result",
    metadata,
    Column("extraction_result_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=False),
    Column("run_id", UUID(as_uuid=True), nullable=False),
    # The executed reference. NULL on the selection-free path:
    # the intervention profile reads a scope's whole screened-in set, with no
    # select run. ``fk_exr_selection`` is MATCH SIMPLE, so a NULL passes it.
    Column("selection_run_id", UUID(as_uuid=True), nullable=True),
    # Fingerprint + full component map: profile, schema, prompt, model, mode,
    # field rules, verifier, window params, max output tokens, retry cap, pass count.
    Column("extraction_provenance", JSONB, nullable=False),
    # Per doc: tss id, status, basis, finding count, fresh|reused, error reason.
    Column("docs", JSONB, nullable=False),
    # Base ladder: selected, extracted, no_findings, failed, fresh, reused,
    # findings total, quote_unverified, basis shares.
    Column("counts", JSONB, nullable=False),
    Column("flags", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_exr_scope_task",
    ),
    ForeignKeyConstraint(
        ["run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_exr_run_task",
    ),
    # The executed selection must exist for this scope (targets uq_selr_scope_run),
    # so a roll-up can never reference a selection that was never written.
    ForeignKeyConstraint(
        ["evidence_scope_id", "selection_run_id"],
        ["selection_result.evidence_scope_id", "selection_result.run_id"],
        name="fk_exr_selection",
    ),
    # Run-local roll-up: same-run re-execution is a loud error, retry = new run.
    UniqueConstraint("evidence_scope_id", "run_id", name="uq_exr_scope_run"),
    Index("ix_exr_task_run", "task_id", "run_id"),
)

# --- Group / facet-level theming ---

GROUPING_FACETS: tuple[str, ...] = (
    "intervention",
    "outcome",
    "unit",
    "barrier_theme",
    "enabler_theme",
    "mechanism_theme",
)

grouping_result = Table(
    "grouping_result",
    metadata,
    Column("grouping_result_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=False),
    Column("run_id", UUID(as_uuid=True), nullable=False),
    Column("extraction_run_id", UUID(as_uuid=True), nullable=False),  # the executed reference
    # Required keys (test-asserted): prompt version, model, mode, facet + source,
    # call/repair counts, value cap, and the inherited extraction base —
    # fingerprint + profile, base-ladder counts, finding-set size + sha256,
    # facet coverage breakdown.
    Column("grouping_provenance", JSONB, nullable=False),
    # Per group: label, description, member values, member finding ids, size,
    # direction spread; plus the ungrouped and no_value residuals, each with its
    # direction spread — run-local by design (capability.md § Cluster persistence):
    # memberships never promote to canonical state.
    Column("groups", JSONB, nullable=False),
    Column("counts", JSONB, nullable=False),
    Column("flags", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # Cross-task FK guards, per the extraction-result precedent.
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_grr_scope_task",
    ),
    ForeignKeyConstraint(
        ["run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_grr_run_task",
    ),
    # The executed extraction must exist for this scope (targets uq_exr_scope_run),
    # so a grouping can never reference an extraction that was never written.
    ForeignKeyConstraint(
        ["evidence_scope_id", "extraction_run_id"],
        ["extraction_result.evidence_scope_id", "extraction_result.run_id"],
        name="fk_grr_extraction",
    ),
    # Run-local roll-up: same-run re-execution is a loud error, retry = new run.
    UniqueConstraint("evidence_scope_id", "run_id", name="uq_grr_scope_run"),
)

# --- Synthesise model ---

synthesis_result = Table(
    "synthesis_result",
    metadata,
    Column("synthesis_result_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=False),
    Column("run_id", UUID(as_uuid=True), nullable=False),
    # Resolved references (all optional — substrate-conditional).
    # NULL run ids skip the composite FK check (MATCH SIMPLE), so each guard binds
    # only when that substrate actually resolved.
    Column("characterisation_run_id", UUID(as_uuid=True), nullable=True),
    Column("selection_run_id", UUID(as_uuid=True), nullable=True),
    Column("extraction_run_id", UUID(as_uuid=True), nullable=True),
    Column("grouping_run_id", UUID(as_uuid=True), nullable=True),
    # The minted artefact — zero-substrate runs fail structurally and write no row,
    # so the link is NOT NULL. The 001 substrate stores the artefact itself; this
    # table is the run-scoped execution roll-up.
    Column(
        "artefact_id",
        UUID(as_uuid=True),
        ForeignKey("artefact.artefact_id"),
        nullable=False,
    ),
    # Required keys (test-asserted): three prompt-surface versions incl. tool schemas,
    # models, judge envelope-policy version, backend modes, per-phase call/turn/repair
    # counts, substrate profile, retrieval scope (doc/unit counts, selection prior +
    # boost, executed retrieval_boosts + unmatched_boosts, reranker mode), section set
    # + source, all caps, per-section tool-call counts + gathered-id hash, inherited
    # chain base per resolved reference.
    Column("synthesis_provenance", JSONB, nullable=False),
    # Per section: title/focus, block_id, assigned group ids, tool-call count, claim
    # counts by type, tier distribution, verification counters, flags.
    Column("blocks", JSONB, nullable=False),
    Column("counts", JSONB, nullable=False),
    Column("flags", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # Cross-task FK guards, per the grouping-result precedent.
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_synr_scope_task",
    ),
    ForeignKeyConstraint(
        ["run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_synr_run_task",
    ),
    # Each resolved reference must exist for this scope (targets the parents'
    # (evidence_scope_id, run_id) uniques), so a roll-up can never reference an
    # upstream run that was never written.
    ForeignKeyConstraint(
        ["evidence_scope_id", "characterisation_run_id"],
        ["characterisation_result.evidence_scope_id", "characterisation_result.run_id"],
        name="fk_synr_characterisation",
    ),
    ForeignKeyConstraint(
        ["evidence_scope_id", "selection_run_id"],
        ["selection_result.evidence_scope_id", "selection_result.run_id"],
        name="fk_synr_selection",
    ),
    ForeignKeyConstraint(
        ["evidence_scope_id", "extraction_run_id"],
        ["extraction_result.evidence_scope_id", "extraction_result.run_id"],
        name="fk_synr_extraction",
    ),
    ForeignKeyConstraint(
        ["evidence_scope_id", "grouping_run_id"],
        ["grouping_result.evidence_scope_id", "grouping_result.run_id"],
        name="fk_synr_grouping",
    ),
    # Run-local roll-up: same-run re-execution is a loud error, retry = new run.
    UniqueConstraint("evidence_scope_id", "run_id", name="uq_synr_scope_run"),
)

# --- Task plan ---

task_plan = Table(
    "plan",
    metadata,
    Column("plan_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("conversation_id", UUID(as_uuid=True), ForeignKey("conversation.id"), nullable=True),
    # NULLABLE — resolved at approval time; the composite FK below binds only
    # once it's set (MATCH SIMPLE, per synthesis_result's optional references).
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=True),
    Column("version", Integer, nullable=False),  # 1..n; amendments append rows
    Column("status", Text, nullable=False),  # proposed|approved|superseded|abandoned
    Column("payload", JSONB, nullable=False),  # the validated TaskPlan dump
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("created_by", Text, nullable=False),  # 'user'|'task_agent' attribution
    Column("approved_at", DateTime(timezone=True), nullable=True),
    # Cross-task FK guard, per the synthesis-result precedent: NULL
    # evidence_scope_id skips the check (MATCH SIMPLE), so the guard binds
    # only once a scope is actually resolved.
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_plan_scope_task",
    ),
    # One plan lineage per task in v1 — amendments append new-version rows.
    UniqueConstraint("task_id", "version", name="uq_plan_task_version"),
    # Composite-FK target for ``evidence_scope.plan_id``: an intent
    # record may name a plan version only of its own task.
    UniqueConstraint("plan_id", "task_id", name="uq_plan_id_task"),
    CheckConstraint(
        "status IN ('proposed', 'approved', 'superseded', 'abandoned')",
        name="ck_plan_status",
    ),
    CheckConstraint("jsonb_typeof(payload) = 'object'", name="ck_plan_payload_object"),
)

# --- Durable task_agent transcript ---

task_agent_transcript = Table(
    "task_agent_transcript",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("conversation_id", UUID(as_uuid=True), ForeignKey("conversation.id"), nullable=True),
    Column("client_turn_id", UUID(as_uuid=True), nullable=False),
    # This is the transcript's ordering coordinate. ``created_at`` remains
    # display metadata only: timestamp ordering is not a conversation order.
    Column("turn_index", Integer, nullable=False),
    Column("user_message", Text, nullable=False),
    Column("reply", Text, nullable=True),
    # ``task_agent_state`` is the raw PlanDraftWire dump used as the next call's
    # ``previous_draft``. ``response`` is the distinct projected API result.
    Column("task_agent_state", JSONB, nullable=True),
    Column("response", JSONB, nullable=True),
    Column("part", JSONB, nullable=True),
    Column("suggestions", JSONB, nullable=False),
    Column("status", Text, nullable=False),  # pending|completed|failed
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("completed_at", DateTime(timezone=True), nullable=True),
    # Who asked for the turn (a user id), and the process that runs it.
    Column("caller", Text, nullable=True),
    Column("owner_process", UUID(as_uuid=True), nullable=True),
    UniqueConstraint("task_id", "client_turn_id", name="uq_tat_task_client_turn"),
    UniqueConstraint("task_id", "turn_index", name="uq_tat_task_turn_index"),
    CheckConstraint(
        "status IN ('pending', 'completed', 'failed')", name="ck_tat_status"
    ),
    CheckConstraint("jsonb_typeof(suggestions) = 'array'", name="ck_tat_suggestions_array"),
)

# --- Capability run ---
#
# The steering-surface walk entity: one row per
# planned capability walk (v1: 'evidence_search' only), carrying the
# approved plan identity at walk open and the walk's terminal status.
# `runs.capability_run_id` (nullable, MATCH SIMPLE) attributes each
# component run to the walk it executed within. Deliberately not modelled:
# composition fields, artefact back-refs (derivable), turn tables.

capability_run = Table(
    "capability_run",
    metadata,
    Column("capability_run_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=False),
    Column("capability", Text, nullable=False),
    # The approved plan identity at walk open.
    Column("plan_id", UUID(as_uuid=True), nullable=False),
    Column("plan_version", Integer, nullable=False),
    Column(
        "status",
        Text,
        nullable=False,
    ),  # running|paused → succeeded/degraded/failed/aborted/interrupted
    Column("session_id", UUID(as_uuid=True), nullable=True),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("ended_at", DateTime(timezone=True), nullable=True),
    # The walk that asked for this one (ADR 0039 decision 3): a
    # longlist walk's option searches are its child walks. NULL for every
    # other walk, including an option search the Task Agent starts for the
    # chat verb *add*. Composite with ``task_id``: a parent is always a walk
    # of the same task.
    Column("parent_capability_run_id", UUID(as_uuid=True), nullable=True),
    # Who caused the start (a user id), and from where.
    Column("started_by", Text, nullable=True),
    Column("start_surface", Text, nullable=True),
    # What a worker needs to take the run that the row lacks; JSON with its own
    # version number under the key ``v``.
    Column("queue_payload", JSONB, nullable=True),
    # When a worker first took the run; empty while it waits.
    Column("first_claimed_at", DateTime(timezone=True), nullable=True),
    # The worker that holds the run (no foreign key: worker rows are deleted), and
    # the fencing number that rises at every claim.
    Column("claimed_by", UUID(as_uuid=True), nullable=True),
    Column("fence", BigInteger, nullable=False, server_default=text("0")),
    # Rises only when a claim follows a worker whose lease ran out.
    Column("crash_resumes", Integer, nullable=False, server_default=text("0")),
    # Why the run was asked to stop: ``cancel`` or ``deploy``; empty otherwise.
    Column("stop_reason", Text, nullable=True),
    # The state a worker needs to carry the run on; JSON with its version under ``v``.
    Column("run_state", JSONB, nullable=True),
    # Cross-task FK guard, per the selection-result precedent.
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_capr_scope_task",
    ),
    ForeignKeyConstraint(
        ["parent_capability_run_id", "task_id"],
        ["capability_run.capability_run_id", "capability_run.task_id"],
        name="fk_capr_parent_task",
        match="SIMPLE",
    ),
    # Composite-FK target for runs.capability_run_id.
    UniqueConstraint("capability_run_id", "task_id", name="uq_capr_id_task"),
    CheckConstraint(
        "capability IN ('evidence_search', 'options_scoping', 'theory_of_change', "
        "'critical_review', 'stakeholder_mapping', 'value_for_money')",
        name="ck_capr_capability",
    ),
    CheckConstraint(
        "status IN ('queued', 'running', 'paused', 'succeeded', 'degraded', 'failed', "
        "'aborted', 'interrupted')",
        name="ck_capr_status",
    ),
    CheckConstraint(
        "stop_reason IS NULL OR stop_reason IN ('cancel', 'deploy')",
        name="ck_capr_stop_reason",
    ),
    Index("ix_capr_parent", "parent_capability_run_id"),
    Index("ix_capr_task_status", "task_id", "status"),
    # One active parentless walk for each task: a second start is refused here.
    Index(
        "uq_capr_one_active",
        "task_id",
        unique=True,
        postgresql_where=text(
            "parent_capability_run_id IS NULL AND status IN ('queued', 'running', 'paused')"
        ),
    ),
    # The claim scan: parentless walks that wait or run, oldest first.
    Index(
        "ix_capr_claim_scan",
        "started_at",
        postgresql_where=text(
            "parent_capability_run_id IS NULL AND status IN ('queued', 'running')"
        ),
    ),
)

# --- Workers, live ticks, jobs, tokens and deploys ---

#: One row for each live process: its heartbeat is the lease on the runs it holds.
worker = Table(
    "worker",
    metadata,
    Column("worker_id", UUID(as_uuid=True), primary_key=True),
    Column("kind", Text, nullable=False),
    Column("runs_walks", Boolean, nullable=False),
    # The release number of the image the process runs; only grows.
    Column("release", BigInteger, nullable=False),
    Column("heartbeat_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("draining", Boolean, nullable=False, server_default=text("false")),
    Column("started_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("kind IN ('api', 'worker')", name="ck_worker_kind"),
)

#: The latest live progress of a walk, one row for each (kind, key); a late reader
#: catches up from here. Rows go when the walk ends.
live_tick = Table(
    "live_tick",
    metadata,
    Column("capability_run_id", UUID(as_uuid=True), primary_key=True),
    Column("kind", Text, primary_key=True),
    Column("key", Text, primary_key=True),
    Column("task_id", UUID(as_uuid=True), nullable=False),
    Column("attempt", Integer, nullable=False, server_default=text("0")),
    Column("payload", JSONB, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    # Cascade: the scripts that remove a task's rows delete its walks and do not
    # know this table.
    ForeignKeyConstraint(
        ["capability_run_id", "task_id"],
        ["capability_run.capability_run_id", "capability_run.task_id"],
        name="fk_live_tick_capr_task",
        ondelete="CASCADE",
    ),
    Index("ix_live_tick_task", "task_id"),
)

#: A model call a route answered with 202 and runs in the API process.
model_job = Table(
    "model_job",
    metadata,
    Column("job_id", UUID(as_uuid=True), primary_key=True),
    Column(
        "task_id",
        UUID(as_uuid=True),
        ForeignKey("task.task_id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("kind", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("caller", Text, nullable=False),  # the user id that asked
    Column("owner_process", UUID(as_uuid=True), nullable=True),
    # A compile's check-in, an upload's upload, or a paper lookup's feedback record.
    Column("subject_id", UUID(as_uuid=True), nullable=True),
    Column("result", JSONB, nullable=True),
    Column("error_code", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("finished_at", DateTime(timezone=True), nullable=True),
    CheckConstraint(
        "kind IN ('compile', 'plan_patch', 'review', 'option_design', 'upload',"
        " 'paper_lookup', 'shortlist_note')",
        name="ck_model_job_kind",
    ),
    CheckConstraint(
        "status IN ('pending', 'completed', 'failed')", name="ck_model_job_status"
    ),
    Index("ix_model_job_task_kind_status", "task_id", "kind", "status"),
)

#: The account's weighted model tokens for one UTC day, as last read from AWS.
token_day = Table(
    "token_day",
    metadata,
    Column("day", Date, primary_key=True),
    Column("weighted_tokens", BigInteger, nullable=False),
    Column("read_at", DateTime(timezone=True), nullable=False),
)

#: One row: whether workers may take runs (cleared after a full-stop deploy).
#: The first deploy's take-over writes the row; no row means it has not run.
deploy_state = Table(
    "deploy_state",
    metadata,
    Column("id", SmallInteger, primary_key=True),
    Column("no_claims", Boolean, nullable=False, server_default=text("false")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("id = 1", name="ck_deploy_state_one_row"),
)

# Two triggers (made by migration, not by this metadata) send ``pg_notify`` on
# channel ``policy_atlas_access`` with the ids only, when a column that decides
# who may read a task changes: ``trg_task_access_notify`` on ``task``
# ({"task_id"}) and ``trg_app_user_access_notify`` on ``app_user`` ({"user_id"}).

# --- Links between tasks (ADR 0037 decision 2) -------------------
#
# A Link says "this task starts from that one". Many-to-many, one row per
# ordered pair, source never itself, and the source's contribution pinned to
# ONE finished walk (`source_capability_run_id`) so what the target inherited
# cannot change under it when the source runs again.
#
# Two rules are deliberately NOT columns. Both tasks must share a project when
# the link is written, but a link whose tasks later stop sharing one is
# **flagged on read, never deleted** — the check lives in
# `task_links_for`. And a link grants no access at all: reading the target
# tells the caller nothing about the source they could not already read.
#
# The option id the data model declares is
# nullable, and guarded to an option of the TARGET task.

task_link = Table(
    "task_link",
    metadata,
    Column("link_id", UUID(as_uuid=True), primary_key=True),
    Column("source_task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("target_task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("source_capability_run_id", UUID(as_uuid=True), nullable=False),
    Column("created_by", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # The option this link feeds. MATCH SIMPLE: NULL skips the guard.
    Column("option_id", UUID(as_uuid=True), nullable=True),
    ForeignKeyConstraint(
        ["option_id", "target_task_id"],
        ["option.option_id", "option.task_id"],
        name="fk_task_link_option_target",
        match="SIMPLE",
    ),
    # The option of the SOURCE task that the target was started for (a theory of
    # change for one scoped option). MATCH SIMPLE: NULL skips the guard.
    Column("source_option_id", UUID(as_uuid=True), nullable=True),
    ForeignKeyConstraint(
        ["source_option_id", "source_task_id"],
        ["option.option_id", "option.task_id"],
        name="fk_task_link_option_source",
        match="SIMPLE",
    ),
    # The pinned walk must belong to the source task — the same cross-task FK
    # guard every composite reference in this schema uses, over
    # ``uq_capr_id_task``.
    ForeignKeyConstraint(
        ["source_capability_run_id", "source_task_id"],
        ["capability_run.capability_run_id", "capability_run.task_id"],
        name="fk_task_link_source_run_task",
    ),
    UniqueConstraint("source_task_id", "target_task_id", name="uq_task_link_pair"),
    CheckConstraint("source_task_id <> target_task_id", name="ck_task_link_distinct"),
    # The read direction is target → sources ("Starts from"), so the target
    # side is the one that needs an index; the source side is covered by
    # ``uq_task_link_pair``'s leading column.
    Index("ix_task_link_target_task_id", "target_task_id"),
)

# --- Options scoping: the option records (ADR 0039 decision 7) -----
#
# An option is a task-scoped row with a stable id and a versioned specified
# design (concept ruling 44). Not a document, not a theme. Option-level
# judgements are keyed ``(option_id, design_version)`` in ``longlist_result``,
# so a changed design can never inherit them.

#: Where an option came from.
OPTION_ORIGINS: tuple[str, ...] = (
    "clustered",
    "suggested",
    "from_evidence_search",
    "added_by_you",
)
#: An option's state. "No in-scope evidence" is a condition, not a state.
OPTION_STATES: tuple[str, ...] = ("included", "excluded")
#: What a membership row's unit is: an intervention profile record of this
#: task, or a linked task's IOF/ICF finding read through the union view.
OPTION_UNIT_KINDS: tuple[str, ...] = ("interventions", "iof", "icf")
#: The relations between options. ``variant_of`` is reserved for task 3.
OPTION_RELATION_KINDS: tuple[str, ...] = ("part_of", "variant_of")
#: An option's place on the shortlist: a Policy
#: Atlas pick, a place the user added, or a pick the user removed. NULL on the
#: row means the option holds no place.
OPTION_SHORTLIST_STATES: tuple[str, ...] = ("proposed", "added_by_you", "set_aside")
#: How an option relates to the measures already in place for the home
#: government. ``none_found`` covers both "not in place" and "cannot tell".
OPTION_STATUSES: tuple[str, ...] = (
    "in_place",
    "in_place_in_part",
    "announced",
    "ended",
    "none_found",
)

_OPTION_ORIGINS_SQL = ", ".join(f"'{o}'" for o in OPTION_ORIGINS)
_OPTION_STATES_SQL = ", ".join(f"'{s}'" for s in OPTION_STATES)
_OPTION_UNIT_KINDS_SQL = ", ".join(f"'{k}'" for k in OPTION_UNIT_KINDS)
_OPTION_RELATION_KINDS_SQL = ", ".join(f"'{k}'" for k in OPTION_RELATION_KINDS)
_OPTION_SHORTLIST_STATES_SQL = ", ".join(f"'{s}'" for s in OPTION_SHORTLIST_STATES)
_OPTION_STATUSES_SQL = ", ".join(f"'{s}'" for s in OPTION_STATUSES)

option = Table(
    "option",
    metadata,
    Column("option_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=False),
    # The specified design: its defining features (offer, obligation, …).
    Column("design", JSONB, nullable=False),
    Column("design_version", Integer, nullable=False, server_default=text("1")),
    # The stated outcomes the option serves, as a JSON array.
    Column("outcomes", JSONB, nullable=False),
    Column("origin", Text, nullable=False),
    Column("state", Text, nullable=False, server_default="included"),
    # ``{constraint, reason, by}`` when excluded; NULL otherwise.
    Column("exclusion", JSONB, nullable=True),
    Column("no_in_scope_evidence", Boolean, nullable=False, server_default=text("false")),
    # Lever typing: NULL until the typing pass has run over the option.
    Column("primary_lever_type", Text, nullable=True),
    Column("secondary_lever_types", JSONB, nullable=False),
    Column("lever_none_fits_reason", Text, nullable=True),
    Column("taxonomy_version", Text, nullable=True),
    # Do minimum · incremental · structural, "as described, not measured".
    Column("ambition", Text, nullable=True),
    Column("ambition_reason", Text, nullable=True),
    # The component run that minted the row; NULL for an option added by hand.
    Column("created_by_run_id", UUID(as_uuid=True), nullable=True),
    # The kept option a duplicate was folded into (constrain's *distinct*
    # merge): its documents moved there and it leaves the list. NULL otherwise.
    Column("merged_into_option_id", UUID(as_uuid=True), nullable=True),
    # The option's place on the shortlist: one of
    # ``OPTION_SHORTLIST_STATES``, or NULL for no place. ``shortlist_reason``
    # is the one-line reason for a Policy Atlas pick.
    Column("shortlist_state", Text, nullable=True),
    Column("shortlist_reason", Text, nullable=True),
    # The longlist status: one of ``OPTION_STATUSES`` for the home government,
    # or NULL when not yet marked; the other places it exists (a JSON array);
    # and one sentence on what choosing it could still add. The basis (a JSON
    # object): where, date, phrase, home government and the matched measures.
    Column("status", Text, nullable=True),
    Column("status_also_in", JSONB, nullable=True),
    Column("would_be_new", Text, nullable=True),
    Column("status_basis", JSONB, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["created_by_run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_option_run_task",
        match="SIMPLE",
    ),
    ForeignKeyConstraint(
        ["merged_into_option_id", "task_id"],
        ["option.option_id", "option.task_id"],
        name="fk_option_merged_into_task",
        match="SIMPLE",
    ),
    CheckConstraint("merged_into_option_id <> option_id", name="ck_option_merged_not_self"),
    # Composite-FK target for membership, relation and ``task_link.option_id``.
    UniqueConstraint("option_id", "task_id", name="uq_option_id_task"),
    CheckConstraint(f"origin IN ({_OPTION_ORIGINS_SQL})", name="ck_option_origin"),
    CheckConstraint(f"state IN ({_OPTION_STATES_SQL})", name="ck_option_state"),
    CheckConstraint(
        f"shortlist_state IN ({_OPTION_SHORTLIST_STATES_SQL})",
        name="ck_option_shortlist_state",
    ),
    CheckConstraint(f"status IN ({_OPTION_STATUSES_SQL})", name="ck_option_status"),
    CheckConstraint(
        "jsonb_typeof(status_also_in) = 'array'", name="ck_option_status_also_in_array"
    ),
    CheckConstraint(
        "jsonb_typeof(status_basis) = 'object'", name="ck_option_status_basis_object"
    ),
    CheckConstraint("design_version >= 1", name="ck_option_design_version"),
    CheckConstraint("jsonb_typeof(outcomes) = 'array'", name="ck_option_outcomes_array"),
    CheckConstraint(
        "jsonb_typeof(secondary_lever_types) = 'array'",
        name="ck_option_secondary_levers_array",
    ),
    Index("ix_option_task", "task_id"),
)

option_membership = Table(
    "option_membership",
    metadata,
    Column("membership_id", UUID(as_uuid=True), primary_key=True),
    Column("option_id", UUID(as_uuid=True), nullable=False),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("unit_kind", Text, nullable=False),
    # A record id (``interventions``) or a finding id (``iof`` / ``icf``).
    Column("unit_id", UUID(as_uuid=True), nullable=False),
    # The task the unit belongs to: this task for its own records, the linked
    # source task for an inherited finding.
    Column("unit_task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    # This task's document row, for own records only.
    Column("task_source_snapshot_id", UUID(as_uuid=True), nullable=True),
    Column("assignment_reason", Text, nullable=True),
    # The document covers the intervention but its abstract does not state the
    # feature that defines this option: counted and shown, never dropped.
    Column("design_feature_not_stated", Boolean, nullable=False, server_default=text("false")),
    Column("assigned_by_run_id", UUID(as_uuid=True), nullable=False),
    ForeignKeyConstraint(
        ["option_id", "task_id"],
        ["option.option_id", "option.task_id"],
        name="fk_om_option_task",
    ),
    ForeignKeyConstraint(
        ["task_source_snapshot_id", "task_id"],
        [
            "task_source_snapshot.task_source_snapshot_id",
            "task_source_snapshot.task_id",
        ],
        name="fk_om_tss_task",
        match="SIMPLE",
    ),
    ForeignKeyConstraint(
        ["assigned_by_run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_om_run_task",
    ),
    UniqueConstraint("option_id", "unit_kind", "unit_id", name="uq_om_option_unit"),
    CheckConstraint(f"unit_kind IN ({_OPTION_UNIT_KINDS_SQL})", name="ck_om_unit_kind"),
    Index("ix_om_task", "task_id"),
)

option_relation = Table(
    "option_relation",
    metadata,
    Column("relation_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("from_option_id", UUID(as_uuid=True), nullable=False),
    Column("to_option_id", UUID(as_uuid=True), nullable=False),
    Column("kind", Text, nullable=False),
    Column("created_by", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["from_option_id", "task_id"],
        ["option.option_id", "option.task_id"],
        name="fk_orel_from_task",
    ),
    ForeignKeyConstraint(
        ["to_option_id", "task_id"],
        ["option.option_id", "option.task_id"],
        name="fk_orel_to_task",
    ),
    UniqueConstraint("from_option_id", "to_option_id", "kind", name="uq_orel_pair_kind"),
    CheckConstraint("from_option_id <> to_option_id", name="ck_orel_distinct"),
    CheckConstraint(f"kind IN ({_OPTION_RELATION_KINDS_SQL})", name="ck_orel_kind"),
)

# The run-keyed longlist roll-up — the characterise pattern. A longlist exists
# when a row of this table exists.
longlist_result = Table(
    "longlist_result",
    metadata,
    Column("longlist_result_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=False),
    Column("run_id", UUID(as_uuid=True), nullable=False),
    # The plan version the longlist was built from ("built from plan version N").
    Column("plan_version", Integer, nullable=False),
    Column("themes", JSONB, nullable=False),
    Column("coverage", JSONB, nullable=False),
    # Keyed ``(option_id, design_version)`` so a changed design cannot inherit them.
    Column("judgements", JSONB, nullable=False),
    Column("guesses", JSONB, nullable=False),
    # Keyed ``[option_id][design_version]``: the eight lines (sentence, mark)
    # and the setting.
    Column("option_profile", JSONB, nullable=False),
    # The latest shortlist proposal: ``{note, provenance}``. The
    # server default stays: the longlist writer's insert does not name this
    # column, and a row with no proposal yet reads ``{}``.
    Column("shortlist", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("counts", JSONB, nullable=False),
    Column("provenance", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_llr_scope_task",
    ),
    ForeignKeyConstraint(
        ["run_id", "task_id"],
        ["runs.run_id", "runs.task_id"],
        name="fk_llr_run_task",
    ),
    UniqueConstraint("evidence_scope_id", "run_id", name="uq_llr_scope_run"),
    Index("ix_llr_task", "task_id"),
)

# --- Options scoping: document reads and the stored baseline ------------
#
# Every walk-owned row carries ``(capability_run_id, task_id)`` as one
# composite key over ``uq_capr_id_task``, so a row can never name a walk of
# another task.

#: What a document was read for.
DOCUMENT_READ_PURPOSES: tuple[str, ...] = ("first_read", "analyst", "chat")
#: Who put a measure in the ledger.
BASELINE_MEASURE_ORIGINS: tuple[str, ...] = ("model", "user")

_DOCUMENT_READ_PURPOSES_SQL = ", ".join(f"'{p}'" for p in DOCUMENT_READ_PURPOSES)
_BASELINE_MEASURE_ORIGINS_SQL = ", ".join(f"'{o}'" for o in BASELINE_MEASURE_ORIGINS)


def _walk_fk(name: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["capability_run_id", "task_id"],
        ["capability_run.capability_run_id", "capability_run.task_id"],
        name=name,
        match="SIMPLE",
    )


# One row for each read of a document in a task: a first read (its notes and
# outline in ``content``), an analyst's read of a line range (``content`` NULL,
# the range in ``line_from``/``line_to``) or a chat read. ``line_policy`` names
# the line-numbering rule the read used, so a later rule cannot move a cited
# line. Insert only: no code updates a row.
document_read = Table(
    "document_read",
    metadata,
    Column("document_read_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("task_source_snapshot_id", UUID(as_uuid=True), nullable=False),
    Column("purpose", Text, nullable=False),
    Column("step", Text, nullable=False),
    Column("prompt_version", Text, nullable=False),
    Column("line_policy", Text, nullable=False),
    Column("line_from", Integer, nullable=True),
    Column("line_to", Integer, nullable=True),
    Column("content", JSONB, nullable=True),
    Column("capability_run_id", UUID(as_uuid=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["task_source_snapshot_id", "task_id"],
        ["task_source_snapshot.task_source_snapshot_id", "task_source_snapshot.task_id"],
        name="fk_dread_tss_task",
    ),
    _walk_fk("fk_dread_run_task"),
    CheckConstraint(f"purpose IN ({_DOCUMENT_READ_PURPOSES_SQL})", name="ck_dread_purpose"),
    CheckConstraint("line_from <= line_to", name="ck_dread_line_range"),
    # "The reads of this document in this task, for this purpose."
    Index("ix_dread_task_doc_purpose", "task_id", "task_source_snapshot_id", "purpose"),
    comment="Insert only: a stored read is never changed.",
)

# A working paper: the baseline's analysts write five (``option_assessment_id``
# NULL), an option's assessment six. ``meta`` holds how sure, what was looked
# for and not found, what was read, and whether tool calls ran out.
scoping_paper = Table(
    "scoping_paper",
    metadata,
    Column("scoping_paper_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("capability_run_id", UUID(as_uuid=True), nullable=False),
    Column("option_assessment_id", UUID(as_uuid=True), nullable=True),
    Column("kind", Text, nullable=False),
    Column("content", Text, nullable=False),
    Column("meta", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    _walk_fk("fk_spaper_run_task"),
    ForeignKeyConstraint(
        ["option_assessment_id", "task_id"],
        ["option_assessment.option_assessment_id", "option_assessment.task_id"],
        name="fk_spaper_assessment_task",
        match="SIMPLE",
    ),
    Index("ix_spaper_task_run", "task_id", "capability_run_id"),
)

#: The states an option's assessment moves through, in order, then the two ends.
OPTION_ASSESSMENT_STATES: tuple[str, ...] = (
    "queued",
    "searching",
    "reading",
    "analysing",
    "writing",
    "assessed",
    "failed",
)
_OPTION_ASSESSMENT_STATES_SQL = ", ".join(f"'{s}'" for s in OPTION_ASSESSMENT_STATES)

# One row for each assessment of an option at one design version. A rerun
# makes the next ``generation``; its steps read what earlier generations
# stored. ``capability_run_id`` is the option's own child walk (NULL until it
# starts) and ``evidence_scope_id`` its intent record. The page is the
# artefact; ``sections`` its section list.
option_assessment = Table(
    "option_assessment",
    metadata,
    Column("option_assessment_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("option_id", UUID(as_uuid=True), nullable=False),
    Column("design_version", Integer, nullable=False),
    Column("generation", Integer, nullable=False),
    Column("state", Text, nullable=False),
    Column("failure_reason", Text, nullable=True),
    Column("plan_version", Integer, nullable=False),
    Column("capability_run_id", UUID(as_uuid=True), nullable=True),
    Column("evidence_scope_id", UUID(as_uuid=True), nullable=True),
    Column("search_plan", JSONB, nullable=True),
    Column("scheme_ledger", JSONB, nullable=True),
    Column("map", JSONB, nullable=True),
    Column("chain", JSONB, nullable=True),
    Column("preference_checks", JSONB, nullable=True),
    Column("basis", JSONB, nullable=True),
    Column("headline", Text, nullable=True),
    Column("ratings", JSONB, nullable=True),
    Column("artefact_id", UUID(as_uuid=True), nullable=True),
    Column("sections", JSONB, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["option_id", "task_id"],
        ["option.option_id", "option.task_id"],
        name="fk_oassess_option_task",
    ),
    _walk_fk("fk_oassess_run_task"),
    ForeignKeyConstraint(
        ["evidence_scope_id", "task_id"],
        ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
        name="fk_oassess_scope_task",
        match="SIMPLE",
    ),
    ForeignKeyConstraint(
        ["artefact_id", "task_id"],
        ["artefact.artefact_id", "artefact.task_id"],
        name="fk_oassess_artefact_task",
        match="SIMPLE",
    ),
    # Composite-FK target for ``scoping_paper.option_assessment_id``.
    UniqueConstraint("option_assessment_id", "task_id", name="uq_oassess_id_task"),
    UniqueConstraint(
        "option_id", "design_version", "generation", name="uq_oassess_option_version_gen"
    ),
    CheckConstraint(f"state IN ({_OPTION_ASSESSMENT_STATES_SQL})", name="ck_oassess_state"),
    CheckConstraint("generation >= 1", name="ck_oassess_generation"),
    Index("ix_oassess_task", "task_id"),
)

# One row for each report written over the assessed options. ``covers`` is
# a JSON array of ``{option_id, design_version, option_assessment_id}``: the
# set the report compares, so a changed shortlist marks it out of date.
scoping_report = Table(
    "scoping_report",
    metadata,
    Column("scoping_report_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("generation", Integer, nullable=False),
    Column("covers", JSONB, nullable=False),
    Column("scope_line", Text, nullable=True),
    Column("comparison", JSONB, nullable=True),
    Column("artefact_id", UUID(as_uuid=True), nullable=True),
    Column("sections", JSONB, nullable=True),
    Column("capability_run_id", UUID(as_uuid=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    _walk_fk("fk_sreport_run_task"),
    ForeignKeyConstraint(
        ["artefact_id", "task_id"],
        ["artefact.artefact_id", "artefact.task_id"],
        name="fk_sreport_artefact_task",
        match="SIMPLE",
    ),
    CheckConstraint("jsonb_typeof(covers) = 'array'", name="ck_sreport_covers_array"),
    CheckConstraint("generation >= 1", name="ck_sreport_generation"),
    UniqueConstraint("task_id", "generation", name="uq_sreport_task_generation"),
    Index("ix_sreport_task", "task_id"),
)

# One row for each measure in the baseline's ledger. ``events`` is a JSON
# array of ``{date, marks}`` (announced, due to start, started, ended);
# ``newest_support`` is the date of the newest document that supports it. A
# user's correction keeps the value before it in ``changed_from``; a removed
# measure stays as a row with ``removed`` set.
baseline_measure = Table(
    "baseline_measure",
    metadata,
    Column("baseline_measure_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("capability_run_id", UUID(as_uuid=True), nullable=False),
    Column("name", Text, nullable=False),
    Column("what_it_does", Text, nullable=True),
    Column("responsible_body", Text, nullable=True),
    Column("applies_in", Text, nullable=True),
    Column("tier", Text, nullable=True),
    Column("state", Text, nullable=True),
    Column("events", JSONB, nullable=False),
    Column("newest_support", Date, nullable=True),
    Column("sources", JSONB, nullable=False),
    Column("origin", Text, nullable=False),
    Column("removed", Boolean, nullable=False, server_default=text("false")),
    Column("changed_from", JSONB, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    _walk_fk("fk_bmeasure_run_task"),
    CheckConstraint(f"origin IN ({_BASELINE_MEASURE_ORIGINS_SQL})", name="ck_bmeasure_origin"),
    CheckConstraint("jsonb_typeof(events) = 'array'", name="ck_bmeasure_events_array"),
    CheckConstraint("jsonb_typeof(sources) = 'array'", name="ck_bmeasure_sources_array"),
    Index("ix_bmeasure_task_run", "task_id", "capability_run_id"),
)

# One row for each driver of the problem. ``size`` NULL means no size was
# found; ``measures`` names the measures that act on it.
baseline_driver = Table(
    "baseline_driver",
    metadata,
    Column("baseline_driver_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("capability_run_id", UUID(as_uuid=True), nullable=False),
    Column("name", Text, nullable=False),
    Column("evidence", Text, nullable=False),
    Column("size", Text, nullable=True),
    Column("measures", JSONB, nullable=False),
    Column("sources", JSONB, nullable=False),
    Column("position", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    _walk_fk("fk_bdriver_run_task"),
    CheckConstraint("jsonb_typeof(measures) = 'array'", name="ck_bdriver_measures_array"),
    CheckConstraint("jsonb_typeof(sources) = 'array'", name="ck_bdriver_sources_array"),
    Index("ix_bdriver_task_run", "task_id", "capability_run_id"),
)

# One row for each power: the level (or tier) of government, the body that
# holds it, and what it can do.
baseline_power = Table(
    "baseline_power",
    metadata,
    Column("baseline_power_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("capability_run_id", UUID(as_uuid=True), nullable=False),
    Column("level", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("powers", Text, nullable=False),
    Column("sources", JSONB, nullable=False),
    Column("position", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    _walk_fk("fk_bpower_run_task"),
    CheckConstraint("jsonb_typeof(sources) = 'array'", name="ck_bpower_sources_array"),
    Index("ix_bpower_task_run", "task_id", "capability_run_id"),
)

chat_turn = Table(
    "chat_turn",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("conversation_id", UUID(as_uuid=True), ForeignKey("conversation.id"), nullable=False),
    Column("turn_index", Integer, nullable=False),
    Column("client_turn_id", UUID(as_uuid=True), nullable=False),
    Column("user_message", Text, nullable=False),
    Column("answer", Text, nullable=True),
    Column("answer_payload", JSONB, nullable=True),
    Column(
        "capability_run_id",
        UUID(as_uuid=True),
        ForeignKey("capability_run.capability_run_id"),
        nullable=True,
    ),
    Column("status", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("completed_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("conversation_id", "turn_index", name="uq_chat_turn_conv_index"),
    UniqueConstraint("conversation_id", "client_turn_id", name="uq_chat_turn_conv_client"),
    CheckConstraint(
        "status IN ('pending', 'completed', 'failed', 'cancelled')",
        name="ck_chat_turn_status",
    ),
)

# --- Theory of change (ADR 0042) ---
#
# One theory per task, edited in place. Every row carries ``revision``,
# raised on every write, so a stale edit is refused. ``uq_<table>_id_task``
# is the cross-task guard: links, pathway steps and judgements name boxes and
# links of their own task only.

_TOC_ORIGINS_SQL = "'drafted', 'found_in_evidence', 'imported', 'user', 'options_scoping'"
_TOC_STANCES_SQL = "'supports', 'challenges', 'not_about'"
_TOC_SUPPORTS_SQL = "'strong', 'weak', 'mixed', 'refutes', 'not_about'"


def _toc_common() -> list[Column[Any]]:
    """``created_at``, ``updated_at`` and ``revision``."""
    return [
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("updated_at", DateTime(timezone=True), nullable=False),
        Column("revision", Integer, nullable=False, server_default=text("1")),
    ]


def _toc_flags() -> list[Column[Any]]:
    """The changed-by-Policy-Atlas flag columns."""
    return [
        Column("pa_changed", Boolean, nullable=False, server_default=text("false")),
        Column("pa_change_reason", Text, nullable=True),
        Column("prior_version", JSONB, nullable=True),
        Column("user_edited", Boolean, nullable=False, server_default=text("false")),
    ]


toc_box = Table(
    "toc_box",
    metadata,
    Column("box_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("layer", Text, nullable=False),
    # Short stable label, e.g. ``S3``; set by ``theory_of_change.store.insert``.
    Column("code", Text, nullable=True),
    Column("text", Text, nullable=False),
    Column("dosage", Text, nullable=True),
    Column("result_criteria", JSONB, nullable=False),
    Column("indicator", Text, nullable=True),
    # Written by summarise; boxes are described, not graded.
    Column("description", Text, nullable=True),
    # Where the change has been seen, from its case studies, and the documents it cites.
    Column("seen_in", Text, nullable=True),
    Column("seen_in_cites", JSONB, nullable=True),
    Column("origin", Text, nullable=False),
    *_toc_flags(),
    Column("position", JSONB, nullable=True),
    # Who last edited the box and when: a user id, resolved to a name on read.
    Column("edited_by", Text, nullable=True),
    Column("edited_at", DateTime(timezone=True), nullable=True),
    *_toc_common(),
    UniqueConstraint("box_id", "task_id", name="uq_toc_box_id_task"),
    CheckConstraint(
        "layer IN ('input', 'output', 'outcome_short', 'outcome_long', 'impact',"
        " 'failure_outcome')",
        name="ck_toc_box_layer",
    ),
    CheckConstraint(f"origin IN ({_TOC_ORIGINS_SQL})", name="ck_toc_box_origin"),
    Index("ix_toc_box_task", "task_id"),
)

toc_link = Table(
    "toc_link",
    metadata,
    Column("link_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("source_box_id", UUID(as_uuid=True), nullable=False),
    Column("target_box_id", UUID(as_uuid=True), nullable=False),
    # Short stable label, e.g. ``#5``; set by ``theory_of_change.store.insert``.
    Column("code", Text, nullable=True),
    Column("if_text", Text, nullable=False),
    Column("for_text", Text, nullable=False),
    Column("then_text", Text, nullable=False),
    Column("because_text", Text, nullable=False),
    # What must hold for the link to work here: the Magenta Book's assumptions.
    Column("conditions", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("sentence", Text, nullable=True),
    # A short title (at most 8 words), written by summarise.
    Column("title", Text, nullable=True),
    # What the documents found and whether it holds here, one sentence,
    # and the documents (task source snapshot ids) it cites.
    Column("evidence_sentence", Text, nullable=True),
    Column("evidence_cites", JSONB, nullable=True),
    # The two sentences written before the single evidence sentence; kept for
    # old rows, no longer written.
    Column("elsewhere_sentence", Text, nullable=True),
    Column("here_sentence", Text, nullable=True),
    Column("critical", Boolean, nullable=False, server_default=text("false")),
    # The edit-flag columns: which item hash's judgements count, and the
    # hash a user, a same-meaning check or choose kept them for.
    Column("counted_hash", Text, nullable=True),
    Column("kept_hash", Text, nullable=True),
    Column("kept_by", Text, nullable=True),
    Column("origin", Text, nullable=False),
    *_toc_flags(),
    # Who last edited the link and when.
    Column("edited_by", Text, nullable=True),
    Column("edited_at", DateTime(timezone=True), nullable=True),
    *_toc_common(),
    UniqueConstraint("link_id", "task_id", name="uq_toc_link_id_task"),
    UniqueConstraint("task_id", "source_box_id", "target_box_id", name="uq_toc_link_pair"),
    ForeignKeyConstraint(
        ["source_box_id", "task_id"],
        ["toc_box.box_id", "toc_box.task_id"],
        name="fk_toc_link_source",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["target_box_id", "task_id"],
        ["toc_box.box_id", "toc_box.task_id"],
        name="fk_toc_link_target",
        ondelete="CASCADE",
    ),
    CheckConstraint("source_box_id <> target_box_id", name="ck_toc_link_distinct"),
    CheckConstraint("kept_by IN ('user', 'check', 'choose')", name="ck_toc_link_kept_by"),
    CheckConstraint(f"origin IN ({_TOC_ORIGINS_SQL})", name="ck_toc_link_origin"),
    # At most one critical connection per task.
    Index("uq_toc_link_one_critical", "task_id", unique=True, postgresql_where=text("critical")),
)

toc_band_item = Table(
    "toc_band_item",
    metadata,
    Column("item_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("band", Text, nullable=False),
    Column("text", Text, nullable=False),
    Column("sort_order", Integer, nullable=False),
    Column("origin", Text, nullable=False),
    *_toc_common(),
    CheckConstraint("band IN ('context', 'supporting')", name="ck_toc_band"),
    CheckConstraint(f"origin IN ({_TOC_ORIGINS_SQL})", name="ck_toc_band_item_origin"),
    Index("ix_toc_band_item_task", "task_id"),
)

toc_pathway = Table(
    "toc_pathway",
    metadata,
    Column("pathway_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("kind", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("reason", Text, nullable=True),
    Column("label", Text, nullable=False),
    Column("origin", Text, nullable=False),
    *_toc_flags(),
    *_toc_common(),
    UniqueConstraint("pathway_id", "task_id", name="uq_toc_pathway_id_task"),
    CheckConstraint("kind IN ('success', 'failure')", name="ck_toc_pathway_kind"),
    CheckConstraint("status IN ('kept', 'set_aside')", name="ck_toc_pathway_status"),
    CheckConstraint(f"origin IN ({_TOC_ORIGINS_SQL})", name="ck_toc_pathway_origin"),
    Index("ix_toc_pathway_task", "task_id"),
)

# A pathway's links in order. A deleted link leaves a gap: the pathway reads
# *broken*.
toc_pathway_link = Table(
    "toc_pathway_link",
    metadata,
    Column("pathway_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("position", Integer, primary_key=True),
    Column("link_id", UUID(as_uuid=True), nullable=False),
    *_toc_common(),
    ForeignKeyConstraint(
        ["pathway_id", "task_id"],
        ["toc_pathway.pathway_id", "toc_pathway.task_id"],
        name="fk_toc_pathway_link_pathway",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["link_id", "task_id"],
        ["toc_link.link_id", "toc_link.task_id"],
        name="fk_toc_pathway_link_link",
        ondelete="CASCADE",
    ),
)

# One judgement: one link, one document, a stance and quote per question.
# Insert-only, keyed by the item hash it judged.
toc_item_evidence = Table(
    "toc_item_evidence",
    metadata,
    Column("evidence_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("link_id", UUID(as_uuid=True), nullable=False),
    Column("case_box_id", UUID(as_uuid=True), nullable=True),
    Column("task_source_snapshot_id", UUID(as_uuid=True), nullable=False),
    Column("capability_run_id", UUID(as_uuid=True), nullable=False),
    # One verdict per link: the judge's support, its quote and relevance R 0-3.
    Column("support", Text, nullable=False),
    Column("quote", Text, nullable=True),
    Column("relevance", SmallInteger, nullable=False),
    Column("relevance_reason", Text, nullable=True),
    # The two questions asked before one verdict per link; kept for old rows,
    # no longer written.
    Column("stance_elsewhere", Text, nullable=True),
    Column("quote_elsewhere", Text, nullable=True),
    Column("stance_here", Text, nullable=True),
    Column("quote_here", Text, nullable=True),
    Column("condition", Text, nullable=True),
    Column("case_study", JSONB, nullable=True),
    Column("indicator", Text, nullable=True),
    Column("robust_model", Boolean, nullable=True),
    Column("item_hash", Text, nullable=False),
    # When the figures call for this judgement succeeded: not asked again.
    Column("figures_checked_at", DateTime(timezone=True), nullable=True),
    # The user's edits to the evidence: removed from the link, their own
    # scores in place of the judge's, a study they added. User ids, resolved on read.
    Column("excluded_by", Text, nullable=True),
    Column("excluded_at", DateTime(timezone=True), nullable=True),
    Column("support_override", Text, nullable=True),
    Column("relevance_override", Integer, nullable=True),
    Column("override_by", Text, nullable=True),
    Column("override_at", DateTime(timezone=True), nullable=True),
    Column("added_by", Text, nullable=True),
    # Evidence found after the first check waits for the user: only
    # ``counted`` rows count; ``decided_*`` say who accepted or rejected it.
    Column("status", Text, nullable=False, server_default=text("'counted'")),
    Column("decided_by", Text, nullable=True),
    Column("decided_at", DateTime(timezone=True), nullable=True),
    *_toc_common(),
    ForeignKeyConstraint(
        ["link_id", "task_id"],
        ["toc_link.link_id", "toc_link.task_id"],
        name="fk_toc_evidence_link",
        ondelete="CASCADE",
    ),
    # Only ``case_box_id`` is nulled when the box goes (PostgreSQL 15+): a
    # plain SET NULL would null ``task_id`` too.
    ForeignKeyConstraint(
        ["case_box_id", "task_id"],
        ["toc_box.box_id", "toc_box.task_id"],
        name="fk_toc_evidence_case_box",
        ondelete="SET NULL (case_box_id)",
    ),
    ForeignKeyConstraint(
        ["task_source_snapshot_id", "task_id"],
        ["task_source_snapshot.task_source_snapshot_id", "task_source_snapshot.task_id"],
        name="fk_toc_evidence_tss",
    ),
    ForeignKeyConstraint(
        ["capability_run_id", "task_id"],
        ["capability_run.capability_run_id", "capability_run.task_id"],
        name="fk_toc_evidence_capr",
    ),
    UniqueConstraint(
        "link_id", "task_source_snapshot_id", "item_hash", name="uq_toc_evidence_link_doc_hash"
    ),
    CheckConstraint(
        f"stance_elsewhere IN ({_TOC_STANCES_SQL}) AND stance_here IN ({_TOC_STANCES_SQL})",
        name="ck_toc_evidence_stances",
    ),
    CheckConstraint(
        "(stance_elsewhere = 'not_about' OR quote_elsewhere IS NOT NULL) "
        "AND (stance_here = 'not_about' OR quote_here IS NOT NULL)",
        name="ck_toc_evidence_quotes",
    ),
    CheckConstraint(f"support IN ({_TOC_SUPPORTS_SQL})", name="ck_toc_evidence_support"),
    CheckConstraint("relevance BETWEEN 0 AND 3", name="ck_toc_evidence_relevance"),
    CheckConstraint(
        "support = 'not_about' OR quote IS NOT NULL", name="ck_toc_evidence_support_quote"
    ),
    CheckConstraint(
        "status IN ('counted', 'pending', 'rejected')", name="ck_toc_item_evidence_status"
    ),
    CheckConstraint(
        "support_override IS NULL OR support_override IN"
        " ('strong', 'weak', 'mixed', 'refutes', 'not_about')",
        name="ck_toc_item_evidence_support_override",
    ),
    CheckConstraint(
        "relevance_override IS NULL OR relevance_override BETWEEN 0 AND 3",
        name="ck_toc_item_evidence_relevance_override",
    ),
    Index("ix_toc_evidence_task_link_hash", "task_id", "link_id", "item_hash"),
)

#: Edits Policy Atlas suggests (the review after edits, the Task Agent's chat), each
#: waiting for the user's Accept or Reject.
toc_proposal = Table(
    "toc_proposal",
    metadata,
    Column("proposal_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("source", Text, nullable=False),
    Column("summary", Text, nullable=False),
    Column("edits", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("report_findings", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("status", Text, nullable=False, server_default=text("'open'")),
    *_toc_common(),
    CheckConstraint(
        "source IN ('review', 'chat', 'discover', 'draft')", name="ck_toc_proposal_source"
    ),
    CheckConstraint("status IN ('open', 'closed')", name="ck_toc_proposal_status"),
    Index("ix_toc_proposal_task", "task_id"),
)

#: One number a judged document reports about a link's cause or effect.
toc_figure = Table(
    "toc_figure",
    metadata,
    Column("figure_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("link_id", UUID(as_uuid=True), nullable=False),
    Column("task_source_snapshot_id", UUID(as_uuid=True), nullable=False),
    Column("item_hash", Text, nullable=False),
    # source / target: a level of that box; link: the link's effect.
    Column("box", Text, nullable=False),
    Column("measure", Text, nullable=False),
    # As reported, and parsed where it can be (null when not a plain number).
    Column("value_text", Text, nullable=False),
    Column("value", Float, nullable=True),
    Column("ci_lower_text", Text, nullable=True),
    Column("ci_lower", Float, nullable=True),
    Column("ci_upper_text", Text, nullable=True),
    Column("ci_upper", Float, nullable=True),
    Column("unit", Text, nullable=True),
    Column("effect_size_type", Text, nullable=False),
    Column("population", Text, nullable=True),
    Column("place", Text, nullable=True),
    Column("year", Text, nullable=True),
    Column("n", Integer, nullable=True),
    Column("k", Integer, nullable=True),
    Column("quote", Text, nullable=False),
    # One plain sentence explaining the figure (toc_figures_v2).
    Column("statement", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["link_id", "task_id"],
        ["toc_link.link_id", "toc_link.task_id"],
        name="fk_toc_figure_link",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["task_source_snapshot_id", "task_id"],
        ["task_source_snapshot.task_source_snapshot_id", "task_source_snapshot.task_id"],
        name="fk_toc_figure_tss",
    ),
    CheckConstraint("box IN ('source', 'target', 'link')", name="ck_toc_figure_box"),
    CheckConstraint(
        "effect_size_type IN ('absolute_change', 'relative_change', 'standardised', 'ratio',"
        " 'level')",
        name="ck_toc_figure_effect_type",
    ),
    Index("ix_toc_figure_task_link", "task_id", "link_id"),
)

#: Files a user gives a task, for any capability (one table and one bucket for
#: all). The file lives in the upload
#: store (S3, or a local folder in development) under ``object_key``; this row
#: says what it is, why it was uploaded (``purpose``) and who uploaded it.
task_upload = Table(
    "task_upload",
    metadata,
    Column("upload_id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=False),
    Column("purpose", Text, nullable=False),
    Column("object_key", Text, nullable=False),
    Column("file_name", Text, nullable=False),
    Column("content_type", Text, nullable=False),
    Column("size_bytes", Integer, nullable=False),
    Column("sha256", Text, nullable=False),
    Column("uploaded_by", Text, nullable=False),
    Column("uploaded_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("purpose IN ('toc_theory')", name="ck_task_upload_purpose"),
    CheckConstraint(
        "content_type IN ('image/png', 'image/jpeg', 'application/pdf')",
        name="ck_task_upload_type",
    ),
    CheckConstraint("size_bytes > 0 AND size_bytes <= 10485760", name="ck_task_upload_size"),
    Index("ix_task_upload_task", "task_id"),
)

#: One object made in Labs, the in-app space for trying new features before they
#: get their own tables: a value model, a chat and its messages, a background run,
#: a proposal an agent made, a comment. ``kind`` says which; ``payload`` holds the
#: rest. The task gives tenancy and access. ``created_by_agent`` is null when a
#: person acted, else the agent that acted for ``created_by_user_id``.
#: ``depends_on`` lists ``{"kind", "id", "revision"}`` the object was built from;
#: ``stale`` turns on when one of them changes. ``revision`` counts edits, so an
#: edit made against an old copy is refused (compare-and-apply).
labs_object = Table(
    "labs_object",
    metadata,
    Column("id", Text, primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task.task_id"), nullable=True),
    Column("kind", Text, nullable=False),
    Column("parent_id", Text, ForeignKey("labs_object.id", ondelete="CASCADE"), nullable=True),
    Column("status", Text, nullable=True),
    Column("title", Text, nullable=True),
    Column("payload", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("created_by_user_id", Text, nullable=False),
    Column("created_by_agent", Text, nullable=True),
    Column("depends_on", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("stale", Boolean, nullable=False, server_default=text("false")),
    Column("revision", Integer, nullable=False, server_default=text("1")),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Index("ix_labs_object_task_kind", "task_id", "kind"),
)


# --- In-app feedback -------------------------------------------------------
#
# Postgres is the system of record for feedback. Each row of `feedback_event`
# joins to a pipeline artefact (`target_type`, `target_id`), to the user-facing
# run (`capability_run_id`), to that run's Langfuse trace (`trace_id`) and to
# the user (`user_id`, then `user_profile` for department and job).
#
# Closed vocabularies are Text columns with a CHECK, as in the rest of this
# file: a CHECK can be dropped and re-created by a migration, a Postgres enum
# value cannot be removed.

FEEDBACK_KINDS: tuple[str, ...] = (
    "citation_flag",
    "missing_paper",
    "screening_override",
    "use_intent",
    "claim_flag",
    "problem_report",
    "rating",
    "use_outcome",
    "strength_flag",
)
#: Kinds where a second submit changes or retracts the first. One active row
#: per (user, target, kind): `uq_feedback_event_active_toggle`.
FEEDBACK_TOGGLE_KINDS: tuple[str, ...] = (
    "citation_flag",
    "screening_override",
    "use_intent",
    "claim_flag",
    "rating",
    "use_outcome",
    "strength_flag",
)
FEEDBACK_SURFACES: tuple[str, ...] = (
    "report_references",
    "sources_all",
    "report_foot",
    "sources_tab",
    "screened_out_row",
    "report_key_findings",
    "report_claim_sidebar",
    "app_header",
    "toc_result",
    "scoping_report",
    "tasks_list_follow_up",
    "output_follow_up",
    # The action row (a rating) on the five smaller outputs.
    "chat_answer",
    "report_section",
    "findings_row",
    "toc_link_panel",
    "scoping_assessment",
    # The action row on a source's pane.
    "source_dossier",
)
FEEDBACK_TARGET_TYPES: tuple[str, ...] = (
    "document",
    "run",
    "report",
    "claim",
    "task",
    # The five smaller outputs that take a rating.
    "chat_answer",
    "section",
    "finding",
    "toc_link",
    "assessment",
    # A source as its pane shows it. ``document`` is a citation or strength flag's.
    "source",
    # A section of a theory-of-change report, which takes a rating.
    "toc_section",
)
#: What a follow-up ("Did you use this in your work?") can be about: a report,
#: or the task for a theory of change, which has no report row.
FOLLOW_UP_TARGET_TYPES: tuple[str, ...] = ("report", "task")
MISSING_PAPER_FAILURE_STAGES: tuple[str, ...] = (
    "unresolved",
    "cited",
    "not_cited",
    "not_selected",
    "screened_out_s2",
    "screened_out_s1",
    "acquired_only",
    "not_retrieved",
)
#: Stable codes for the "main use" answers. The labels (J1 to J7) will change
#: after user testing; they live in one frontend file and are not stored.
PROFILE_JOBS: tuple[str, ...] = (
    "j1",
    "j2",
    "j3",
    "j4",
    "j5",
    "j6",
    "j7",
    "other",
    "not_sure",
)
PROFILE_SOURCES: tuple[str, ...] = ("signup", "migration", "waitlist")
#: Stable codes for the government professions, from the four types on GOV.UK
#: ("Government professions", updated 30 September 2026): operational delivery,
#: policy, the functional professions, then the specialist professions. The
#: labels live in one frontend file and are not stored. ``none`` is the answer
#: "No profession": NULL means that the user gave no answer.
PROFILE_PROFESSIONS: tuple[str, ...] = (
    "none",
    "operational_delivery",
    "policy",
    # Functional professions.
    "actuary",
    "commercial",
    "communications",
    "counter_fraud",
    "cyber",
    "debt",
    "digital_and_data",
    "economics",
    "finance",
    "geography",
    "grants",
    "human_resources",
    "internal_audit",
    "legal",
    "project_delivery",
    "property",
    "operational_research",
    "risk_management",
    "security",
    "social_research",
    "statistics",
    # Specialist professions.
    "corporate_finance",
    "intelligence_analysis",
    "knowledge_and_information_management",
    "clinical",
    "occupational_psychology",
    "planning",
    "planning_inspection",
    "science_and_engineering",
    "tax",
    "veterinary",
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    """Return the SQL text of a CHECK that limits a column to a closed list.

    Args:
        column: The column name.
        values: The permitted values. They are constants in this module, never
            user input, so they are safe to put in the SQL text.

    Returns:
        SQL such as ``kind IN ('a', 'b')``.
    """
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


feedback_event = Table(
    "feedback_event",
    metadata,
    # Also the id of the mirrored Langfuse score, so the two records reconcile.
    Column("feedback_event_id", UUID(as_uuid=True), primary_key=True),
    # The token `sub` of the person who gives the feedback (not always the
    # owner of the run).
    Column("user_id", Text, ForeignKey("app_user.user_id"), nullable=False),
    # The user-facing run. NULL only for a problem report made before a run exists.
    Column(
        "capability_run_id",
        UUID(as_uuid=True),
        ForeignKey("capability_run.capability_run_id"),
        nullable=True,
    ),
    # Copied from `runs.trace_id` of the component that the kind is about.
    Column("trace_id", Text, nullable=True),
    Column("surface", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("target_type", Text, nullable=False),
    # An internal id as text: `task_source_snapshot_id` for a document,
    # `capability_run_id` for a run, `artefact_id` for a report, `unit_id` for a
    # claim, `task_id` for a task (a theory of change).
    Column("target_id", Text, nullable=True),
    Column("payload", JSONB, nullable=False),
    Column("pa_version", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    # A toggle or an undo sets this. Rows are never deleted.
    Column("retracted_at", DateTime(timezone=True), nullable=True),
    CheckConstraint(_in_list("kind", FEEDBACK_KINDS), name="ck_feedback_event_kind"),
    CheckConstraint(_in_list("surface", FEEDBACK_SURFACES), name="ck_feedback_event_surface"),
    CheckConstraint(
        _in_list("target_type", FEEDBACK_TARGET_TYPES), name="ck_feedback_event_target_type"
    ),
    CheckConstraint("jsonb_typeof(payload) = 'object'", name="ck_feedback_event_payload_object"),
    Index("ix_feedback_event_run", "capability_run_id"),
    Index("ix_feedback_event_user", "user_id"),
    Index("ix_feedback_event_kind_created", "kind", "created_at"),
    Index("ix_feedback_event_target", "target_type", "target_id"),
    # Toggle idempotency: at most one active row per (user, target, kind).
    Index(
        "uq_feedback_event_active_toggle",
        "user_id",
        "target_type",
        "target_id",
        "kind",
        unique=True,
        postgresql_where=text(
            f"retracted_at IS NULL AND {_in_list('kind', FEEDBACK_TOGGLE_KINDS)}"
        ),
    ),
)

# The first time a follow-up was shown to a user, once per user and target. The
# response rate of the follow-up is answered over shown over eligible: this
# table is "shown". The browser's storage cannot give it to SQL.
follow_up_shown = Table(
    "follow_up_shown",
    metadata,
    Column("user_id", Text, ForeignKey("app_user.user_id"), primary_key=True),
    # The same target as the `feedback_event` row of the answer.
    Column("target_type", Text, primary_key=True),
    Column("target_id", Text, primary_key=True),
    Column("shown_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(
        _in_list("target_type", FOLLOW_UP_TARGET_TYPES), name="ck_follow_up_shown_target_type"
    ),
)

# One row per `missing_paper` event. `failure_stage` is NULL while the
# resolver is still at work (the pending state).
missing_paper_resolution = Table(
    "missing_paper_resolution",
    metadata,
    Column(
        "feedback_event_id",
        UUID(as_uuid=True),
        ForeignKey("feedback_event.feedback_event_id"),
        primary_key=True,
    ),
    # The matched document: a `task_source_snapshot_id` when the paper is in
    # the task, else the external id that the resolver found (OpenAlex id or DOI).
    Column("resolved_id", Text, nullable=True),
    Column("failure_stage", Text, nullable=True),
    Column("resolver_confidence", Float, nullable=True),
    Column("resolved_at", DateTime(timezone=True), nullable=True),
    CheckConstraint(
        _in_list("failure_stage", MISSING_PAPER_FAILURE_STAGES),
        name="ck_missing_paper_resolution_failure_stage",
    ),
)

# The onboarding profile. A profile, not a feedback event. A row exists from
# the first "Skip for now" or the first completed form. The answers are NULL
# until `completed_at` is set.
user_profile = Table(
    "user_profile",
    metadata,
    Column("user_id", Text, ForeignKey("app_user.user_id"), primary_key=True),
    # Where the user works: the name of an organisation that the user picked,
    # or the text that the user typed for "Other". The role: free text.
    Column("department", Text, nullable=True),
    Column("role", Text, nullable=True),
    # Optional: one code from PROFILE_PROFESSIONS.
    Column("profession", Text, nullable=True),
    # The uses that the user picked: one or more codes from PROFILE_JOBS.
    Column("jobs", ARRAY(Text), nullable=True),
    # Optional: what the user typed for the use ``other`` ("Something else").
    Column("jobs_other", Text, nullable=True),
    Column("panel_opt_in", Boolean, nullable=True),
    # How the user arrived. Nothing in the app knows this; ops supply it.
    Column("source", Text, nullable=True),
    Column("completed_at", DateTime(timezone=True), nullable=True),
    Column("skipped_once_at", DateTime(timezone=True), nullable=True),
    CheckConstraint(
        f"jobs <@ ARRAY[{', '.join(repr(job) for job in PROFILE_JOBS)}]::text[]",
        name="ck_user_profile_jobs",
    ),
    CheckConstraint(
        _in_list("profession", PROFILE_PROFESSIONS), name="ck_user_profile_profession"
    ),
    CheckConstraint(_in_list("source", PROFILE_SOURCES), name="ck_user_profile_source"),
    # The first three questions are required to complete the profile. A CHECK
    # passes on NULL, so `jobs IS NOT NULL` is necessary: cardinality(NULL)
    # is NULL, not 0.
    CheckConstraint(
        "completed_at IS NULL OR (department IS NOT NULL AND role IS NOT NULL "
        "AND jobs IS NOT NULL AND cardinality(jobs) > 0)",
        name="ck_user_profile_completed_has_answers",
    ),
)
