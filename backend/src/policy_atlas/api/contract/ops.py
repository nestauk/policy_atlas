"""The ops-host contract: what the ops pages send and receive (task 065, B4, B7).

Served only by the ops service (``POLICY_ATLAS_SERVICE_ROLE=ops``) under
``/api/v1/ops``, and exported to its own OpenAPI document
(``frontend/openapi-ops.json``). Nothing here is reachable on the public API,
so this is the one package module that may carry another person's email
address: the ops pages are the ops-facing use ``app_user.email`` was stored
for, and they are reachable only by ops-role holders on the address-gated
host (contract B4).

Shapes follow the command functions in :mod:`policy_atlas.ops.commands`,
which every write goes through. A bulk action is a list of subjects; the
route runs the command once per subject and answers with one
:class:`ActionResult` each, so one failure leaves the others recorded.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

from policy_atlas.core.schema import FEATURE_KEYS
from policy_atlas.ops.mail import BODY_MAX, BUTTON_LABEL_MAX, IMAGE_ALT_MAX, SUBJECT_MAX, Kind

from .tenancy import OrganisationRef
from .waitlist import WaitlistSignup

#: Upper bounds on free text the ops pages send; the command functions
#: validate meaning, these only bound size.
OPS_NAME_MAX = 200
OPS_EMAIL_MAX = 320
#: The most cohorts one Add person or Approve may name.
OPS_COHORTS_MAX = 10
#: The most subjects one bulk action takes. The people list is the whole
#: user base (under a hundred people), so this is a sanity bound, not paging.
OPS_BULK_MAX = 200


class LimitSourceOut(BaseModel):
    """Where one limit came from (contract B12).

    Args:
        kind: A fixed word the pages branch on; never an operator-typed name.
        name: The cohort's or organisation's name for those two kinds, else ``None``.
    """

    kind: Literal["person", "cohort", "organisation", "default", "administrator"]
    name: str | None = None


class LimitsOut(BaseModel):
    """The limits that apply to one person after resolution (contract B12).

    Args:
        task_quota_per_year: Tasks the person may create in 365 days, or
            ``None`` for no limit (an administrator, or an override of 0).
        runs_per_user: Walks the person's tasks may hold at once, or ``None``
            for no limit (an override of 0).
        task_quota_from: Where the task quota came from.
        runs_from: The same for the run cap.
    """

    task_quota_per_year: int | None
    runs_per_user: int | None
    task_quota_from: LimitSourceOut
    runs_from: LimitSourceOut


class QuotaSet(BaseModel):
    """The two override fields of a quota form (contract B12).

    ``None`` clears the override so the next level applies; ``0`` means no
    limit. Both fields are always sent: the form shows both.
    """

    model_config = ConfigDict(extra="forbid")

    # Required, nullable: a body that leaves one out must not clear it by
    # accident.
    task_quota_per_year: int | None = Field(ge=0)
    runs_per_user: int | None = Field(ge=0)


class FeatureSettings(BaseModel):
    """One subject's own setting for every feature (ADR 0052).

    ``True`` is on, ``False`` is off, ``None`` is no setting: the subject
    inherits. In a request every feature is sent, so a body that leaves one out
    is refused rather than clearing it by accident. In an answer it is what the
    person, cohort or organisation has stored.
    """

    model_config = ConfigDict(extra="forbid")

    # Required, nullable, and a real true or false: one field for each key of
    # FEATURE_KEYS, in its order (checked below).
    evidence_search: StrictBool | None
    options_scoping: StrictBool | None
    theory_of_change: StrictBool | None


if tuple(FeatureSettings.model_fields) != FEATURE_KEYS:
    raise RuntimeError("FeatureSettings must have one field for each of FEATURE_KEYS, in order")


class FeatureAccessOut(BaseModel):
    """Whether one feature is on for one person, and where that answer came from.

    Args:
        key: The feature key.
        enabled: Whether the person has the feature.
        source: The setting that decided it: the person's own, a named cohort's,
            a named organisation's, or the default.
    """

    key: str
    enabled: bool
    source: LimitSourceOut


class FeatureDefaultOut(BaseModel):
    """One feature's row in the Defaults section of the Features page.

    Args:
        key: The feature key.
        enabled: The default: the stored one, else the starting default.
        people_with_access: People who have the feature after every setting,
            deactivated people not counted.
        people: Every person who is not deactivated.
    """

    key: str
    enabled: bool
    people_with_access: int
    people: int


class FeatureSubjectOut(BaseModel):
    """A person, cohort or organisation with at least one setting of its own.

    Args:
        kind: ``person``, ``cohort`` or ``organisation``.
        id: The person's user id, or the cohort's or organisation's id.
        name: The display name.
        email: The person's stored address; ``None`` for the other kinds.
        people: The cohort's or organisation's member count; ``None`` for a person.
        features: Its own settings.
    """

    kind: Literal["person", "cohort", "organisation"]
    id: str
    name: str
    email: str | None = None
    people: int | None = None
    features: FeatureSettings


class FeaturesOut(BaseModel):
    """Answer to ``GET /api/v1/ops/features`` and to the default and order writes.

    Args:
        features: Every feature in its order on the New page, with its default
            and counts.
        subjects: Every subject with a setting: organisations, then cohorts,
            then people, each by name.
    """

    features: list[FeatureDefaultOut]
    subjects: list[FeatureSubjectOut]


class FeatureDefaultSet(BaseModel):
    """Body of ``POST /api/v1/ops/features/{feature}/default``: on or off, never inherit."""

    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


class FeatureOrderSet(BaseModel):
    """Body of ``POST /api/v1/ops/features/order``: every feature key once, in the new order."""

    model_config = ConfigDict(extra="forbid")

    features: list[str]

    @field_validator("features")
    @classmethod
    def every_feature_once(cls, features: list[str]) -> list[str]:
        """Refuse a list that is not exactly the known feature keys, each once."""
        if sorted(features) != sorted(FEATURE_KEYS):
            raise ValueError(f"give each feature once: {', '.join(FEATURE_KEYS)}")
        return features


class OrganisationOut(BaseModel):
    """One organisation as the ops pages list it.

    Args:
        org_id: The organisation's identity.
        name: Its display name.
        created_at: When it was created.
        people: How many ``app_user`` rows belong to it.
        task_quota_per_year: Its task-quota override, or ``None`` (inherit).
        runs_per_user: Its run-cap override, or ``None`` (inherit).
        domains: Email domains that join it by self-signup (contract C1).
            Read-only on the ops pages; the CLI edits the table.
        features: Its own feature settings.
    """

    org_id: uuid.UUID
    name: str
    created_at: datetime
    people: int
    task_quota_per_year: int | None = None
    runs_per_user: int | None = None
    domains: list[str]
    features: FeatureSettings


class CohortRef(BaseModel):
    """A cohort as a person's row names it."""

    cohort_id: uuid.UUID
    name: str


class CohortOut(BaseModel):
    """One cohort as the Cohorts page lists it (owner, 2026-11-18).

    Args:
        cohort_id: The cohort's identity.
        name: Its unique display name.
        description: What the group is for, or ``None``.
        starts_on: When it starts, or ``None``.
        ends_on: When it ends, or ``None``.
        links: Web addresses about it (a plan, a sheet, a channel), in order.
        created_at: When it was created.
        people: How many people are in it.
        task_quota_per_year: Its task-quota override, or ``None`` (inherit).
        runs_per_user: Its run-cap override, or ``None`` (inherit).
        features: Its own feature settings.
    """

    cohort_id: uuid.UUID
    name: str
    description: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    links: list[str]
    created_at: datetime
    people: int
    task_quota_per_year: int | None = None
    runs_per_user: int | None = None
    features: FeatureSettings


class CohortSave(BaseModel):
    """Body of ``POST /api/v1/ops/cohorts`` (create) and ``/cohorts/{id}`` (replace).

    Every field is sent: the form shows them all, and an empty optional field
    clears it.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=OPS_NAME_MAX)
    description: str | None = Field(default=None, max_length=2000)
    starts_on: date | None = None
    ends_on: date | None = None
    links: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("links")
    @classmethod
    def bound_links(cls, links: list[str]) -> list[str]:
        """Bound each link's size; the command checks that it is a web address."""
        if any(len(link) > 2000 for link in links):
            raise ValueError("a link is at most 2000 characters")
        return links


class OrganisationCreate(BaseModel):
    """Body of ``POST /api/v1/ops/organisations``."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=OPS_NAME_MAX)


class PersonOut(BaseModel):
    """One person as the ops pages list them (contract B4 "list people").

    Args:
        user_id: The Cognito subject.
        display_name: The stored name (never derived from the email here).
        email: The stored address, or ``None`` for a person who only ever
            signed in. Ops-facing: this shape never leaves the ops host.
        organisation: Their organisation, or ``None`` when unenrolled.
        is_admin: Whether they hold the administrator flag.
        is_ops: Whether they hold the ops role.
        created_at: When the row was created.
        invited_at: When Cognito last sent them an invitation through this
            service, or ``None``. The resend cooldown reads it.
        first_signed_in_at: When they first opened the app, or ``None``.
        deactivated_at: When an operator deactivated them, or ``None`` (task 066).
        task_quota_per_year: Their own override, or ``None``.
        runs_per_user: Their own override, or ``None``.
        tasks_this_year: Tasks they created in the last 365 days.
        last_task_at: When they created their latest task, or ``None``.
        limits: The limits that apply after resolution.
        cohorts: The cohorts they are in, by name.
        features: Their own feature settings.
        feature_access: Each feature after every setting, with its source, in
            the order of the New page.
    """

    user_id: str
    display_name: str
    email: str | None = None
    organisation: OrganisationRef | None = None
    is_admin: bool
    is_ops: bool
    created_at: datetime
    invited_at: datetime | None = None
    first_signed_in_at: datetime | None = None
    deactivated_at: datetime | None = None
    task_quota_per_year: int | None = None
    runs_per_user: int | None = None
    tasks_this_year: int
    last_task_at: datetime | None = None
    limits: LimitsOut
    cohorts: list[CohortRef]
    features: FeatureSettings
    feature_access: list[FeatureAccessOut]


class CohortChoice(BaseModel):
    """The optional cohorts an Add person or an Approve puts the person in.

    Args:
        cohort_ids: Up to :data:`OPS_COHORTS_MAX` cohorts, each named once.
    """

    model_config = ConfigDict(extra="forbid")

    cohort_ids: list[uuid.UUID] = Field(default_factory=list, max_length=OPS_COHORTS_MAX)

    @field_validator("cohort_ids")
    @classmethod
    def refuse_repeats(cls, cohort_ids: list[uuid.UUID]) -> list[uuid.UUID]:
        """Refuse a cohort named twice."""
        if len(set(cohort_ids)) != len(cohort_ids):
            raise ValueError("a cohort is named more than once")
        return cohort_ids


def validate_person_fields(email: str, display_name: str) -> tuple[str, str]:
    """Apply the Add person rules to one address and name.

    Add person and the file check both use this, so a file line passes exactly
    when the same person typed into Add person would. The address is
    lower-cased and shape-checked as the waitlist form and the CLI do:
    Cognito's lookup is an exact, case-sensitive match, so one spelling per
    mailbox is what keeps a second identity from being minted.

    Args:
        email: The address as given.
        display_name: The name as given.

    Returns:
        The lower-cased address and the name, both stripped.

    Raises:
        ValueError: With a sentence for the operator, when either fails.
    """
    email, display_name = email.strip(), display_name.strip()
    try:
        if len(email) > OPS_EMAIL_MAX:
            raise ValueError
        email = WaitlistSignup.validate_email(email)
    except ValueError:
        raise ValueError("this is not an email address.") from None
    if not display_name:
        raise ValueError("the name is empty.")
    if len(display_name) > OPS_NAME_MAX:
        raise ValueError(f"the name is longer than {OPS_NAME_MAX} characters.")
    return email, display_name


class PersonCreate(CohortChoice):
    """Body of ``POST /api/v1/ops/people``: create a person in an organisation.

    The organisation is required (contract B4): a browser-created account is
    never unenrolled. The route calls the ensure-account command, so an
    address that already has an unenrolled account is enrolled without a
    second invitation. The person joins each cohort in ``cohort_ids``. The
    address and name follow :func:`validate_person_fields`. With
    ``reactivate`` false (a people-file run) a deactivated person is refused
    with the ``deactivated`` code, not turned back on.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: str
    display_name: str
    org_id: uuid.UUID
    reactivate: bool = True

    @model_validator(mode="after")
    def validate_person(self) -> PersonCreate:
        """Apply the shared address and name rules."""
        self.email, self.display_name = validate_person_fields(self.email, self.display_name)
        return self


#: Bounds on a people file (CSV text) for the file check.
IMPORT_PEOPLE_MAX = 500
IMPORT_CHARACTERS_MAX = 200_000


class ImportCheck(BaseModel):
    """Body of ``POST /api/v1/ops/people/import-check``: the text of a people file.

    The size rule (:data:`IMPORT_CHARACTERS_MAX`) answers as a file error; the
    field bound here only stops a body far beyond it.
    """

    model_config = ConfigDict(extra="forbid")

    csv: str = Field(max_length=4 * IMPORT_CHARACTERS_MAX)


class ImportRow(BaseModel):
    """One good line of a people file.

    Args:
        line: The file line where the record starts; the header is line 1.
        email: The address, lower-cased.
        display_name: The name.
    """

    line: int
    email: str
    display_name: str


class ImportProblem(BaseModel):
    """One fault in a people file.

    Args:
        line: The file line where the faulty record starts, or ``None`` for a
            fault of the whole file.
        message: A sentence for the operator.
    """

    line: int | None = None
    message: str


class ImportCheckOut(BaseModel):
    """Answer to the file check: the good lines and the faults, in file order."""

    rows: list[ImportRow]
    errors: list[ImportProblem]


class PersonCreatedOut(BaseModel):
    """Answer to ``POST /api/v1/ops/people``.

    Args:
        person: The person as the list now shows them.
        invitation_sent: Whether Cognito sent an invitation on this call.
            ``False`` when the address already had an account.
        reactivated: Whether the address belonged to a deactivated account
            that this call turned back on.
    """

    person: PersonOut
    invitation_sent: bool
    reactivated: bool = False


#: How one subject of a bulk action ended. ``ok`` means the command ran and
#: its audit row is written; ``failed`` means this subject's savepoint was
#: rolled back and a ``failed`` audit row written; ``too_soon`` is the resend
#: cooldown.
ActionOutcome = Literal["ok", "failed", "too_soon"]


class ActionResult(BaseModel):
    """One subject's result inside a bulk action.

    Args:
        user_id: The subject.
        outcome: How it ended.
        message: The command's one-line summary, or the refusal's reason.
        action_id: The ``ops_action`` row's id, or ``None`` for ``too_soon``
            (nothing happened, so nothing was recorded).
    """

    user_id: str
    outcome: ActionOutcome
    message: str
    action_id: uuid.UUID | None = None


class BulkOut(BaseModel):
    """Answer to every bulk action: one result per subject, in request order."""

    results: list[ActionResult]


class BulkSubjects(BaseModel):
    """Body of the bulk actions that need only the subjects (de-enrol, offboard, resend)."""

    model_config = ConfigDict(extra="forbid")

    user_ids: list[str] = Field(min_length=1, max_length=OPS_BULK_MAX)


class BulkCohort(BulkSubjects):
    """Body of ``POST /api/v1/ops/people/cohort-add`` and ``cohort-remove``."""

    cohort_id: uuid.UUID


class BulkEnrol(BulkSubjects):
    """Body of ``POST /api/v1/ops/people/enrol``: enrol or move into ``org_id``."""

    org_id: uuid.UUID


class BulkQuota(BulkSubjects, QuotaSet):
    """Body of ``POST /api/v1/ops/people/quota``: the same two fields for every subject."""


class BulkFeatures(BulkSubjects, FeatureSettings):
    """Body of ``POST /api/v1/ops/people/features``: the same settings for every subject."""


#: A waitlist row's state on the Requests page. ``waiting``: no
#: account yet and no listed domain, so an operator approves it; ``invited``:
#: stamped by the sweep or an approval; ``check``: the address already belongs
#: to another organisation, left for a person to decide.
RequestStatus = Literal["waiting", "invited", "check", "rejected"]


class RequestInvite(BaseModel):
    """Why a waiting request that arrived through an invite link has no account yet.

    Args:
        label: The link's label; ``None`` when no link has the request's code.
        reason: ``unknown_code``, ``wrong_domain``, ``expired``, ``full``,
            ``revoked``, ``next_run`` (the sweep takes it at its next run) or
            ``retry_wait`` (the last try failed; the sweep tries again in a few
            minutes).
        org_id: The organisation the link puts a person in; ``None`` when no
            link has the code. The approve dialog starts from it.
        cohort_ids: The cohorts the link adds a person to.
    """

    label: str | None = None
    org_id: uuid.UUID | None = None
    cohort_ids: list[uuid.UUID] = Field(default_factory=list)
    reason: Literal[
        "unknown_code", "wrong_domain", "expired", "full", "revoked", "next_run", "retry_wait"
    ]


class RequestOut(BaseModel):
    """One waitlist row as the Requests page shows it.

    Args:
        entry_id: The row.
        email: The requested address.
        name: The name they gave.
        organisation: The organisation they typed, if any.
        role_or_reason: Why they asked.
        created_at: When they asked.
        status: See :data:`RequestStatus`.
        account_user_id: The subject once an account exists.
        account_created_at: When the row was stamped.
        note: For ``check``, which organisation the address already belongs
            to; otherwise ``None``.
        invite: For a waiting request that carries an invite code, the link's
            label and why it has no account yet; otherwise ``None``. The code
            itself is never in the answer.
    """

    entry_id: uuid.UUID
    email: str
    name: str
    organisation: str | None = None
    role_or_reason: str
    created_at: datetime
    status: RequestStatus
    account_user_id: str | None = None
    account_created_at: datetime | None = None
    rejected_at: datetime | None = None
    note: str | None = None
    invite: RequestInvite | None = None


class SignupDomainOut(BaseModel):
    """One listed email domain on the Self-signup page.

    Args:
        domain: The email domain, lower-case.
        organisation: The organisation its addresses join.
        enabled: Whether the sweep serves the domain.
        waiting: Requests from the domain that have no account yet, that no
            operator rejected and that the sweep did not refuse for good: the
            people the sweep serves when the domain is on.
    """

    domain: str
    organisation: OrganisationRef
    enabled: bool
    waiting: int


class SelfSignupPageOut(BaseModel):
    """Answer to ``GET /api/v1/ops/self-signup`` and to each write under it.

    Args:
        enabled: Whether the sweep is on (the operator's choice, or the
            configured value until there is one).
        max_per_hour: The hourly cap on accounts the sweep creates.
        domains: The listed domains, by name.
    """

    enabled: bool
    max_per_hour: int
    domains: list[SignupDomainOut]


class SwitchSet(BaseModel):
    """Body that turns the sweep, or one domain, on or off."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool


class SignupDomainCreate(BaseModel):
    """Body of ``POST /api/v1/ops/self-signup/domains``. The domain starts off."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    domain: str = Field(min_length=1, max_length=253)
    org_id: uuid.UUID


class SelfSignupOut(BaseModel):
    """The self-signup sweep's state, shown above the Requests list (contract C3, C4).

    Args:
        enabled: Whether the sweep is on.
        domains: The listed domains that are on.
        sent_this_hour: Invitations the sweep sent in the last hour.
        max_per_hour: The hourly cap.
    """

    enabled: bool
    domains: list[str]
    sent_this_hour: int
    max_per_hour: int


class RequestsOut(BaseModel):
    """Answer to ``GET /api/v1/ops/requests``."""

    items: list[RequestOut]
    self_signup: SelfSignupOut


class ApproveRequest(CohortChoice):
    """Body of ``POST /api/v1/ops/requests/{entry_id}/approve``.

    The person joins each cohort in ``cohort_ids``.
    """

    org_id: uuid.UUID


#: The longest invite-link label.
INVITE_LABEL_MAX = 200


class InviteLinkUpdate(BaseModel):
    """Body of ``POST /api/v1/ops/invite-links/{invite_link_id}``: the fields that may change.

    Send only the values to change; a value left out keeps the stored one, and
    a body with none is refused. The command checks a sent use limit or end
    against the link rules, so a refusal reads as the pages word it.

    Args:
        label: The operator's name for the link.
        max_uses: How many requests the link may redeem.
        expires_at: When it stops working, with its time zone.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    label: str | None = Field(default=None, min_length=1, max_length=INVITE_LABEL_MAX)
    max_uses: int | None = None
    expires_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def refuse_empty(self) -> InviteLinkUpdate:
        """Refuse a body that changes nothing."""
        if self.label is None and self.max_uses is None and self.expires_at is None:
            raise ValueError("send at least one of label, max_uses and expires_at")
        return self


class InviteLinkCreate(CohortChoice):
    """Body of ``POST /api/v1/ops/invite-links``.

    Args:
        label: The operator's name for the link.
        max_uses: How many requests the link may redeem.
        expires_at: When it stops working, with its time zone.
        org_id: The organisation a redeemed request joins.
        allowed_domains: The email domains the link accepts, one each; the
            command lower-cases them and refuses none, more than ten or a repeat.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    label: str = Field(min_length=1, max_length=INVITE_LABEL_MAX)
    max_uses: int
    expires_at: AwareDatetime
    org_id: uuid.UUID
    allowed_domains: list[Annotated[str, Field(max_length=253)]] = Field(max_length=100)


#: An invite link's state, worked out when it is read.
InviteLinkStateOut = Literal["active", "expired", "full", "revoked"]


class InviteLinkOut(BaseModel):
    """One invite link as the Invite links page lists it.

    Args:
        invite_link_id: The link's identity.
        label: The operator's name for it.
        organisation: The organisation a redeemed request joins.
        cohorts: The cohorts a redeemed person joins.
        allowed_domains: The email domains it accepts.
        max_uses: How many requests it may redeem.
        uses: How many it has redeemed.
        expires_at: When it stops working.
        revoked_at: When an operator revoked it, or ``None``.
        created_at: When it was made.
        state: See :data:`InviteLinkStateOut`.
        url: The full web address with the code in its fragment. Ops pages only.
    """

    invite_link_id: uuid.UUID
    label: str
    organisation: OrganisationRef
    cohorts: list[CohortRef]
    allowed_domains: list[str]
    max_uses: int
    uses: int
    expires_at: datetime
    revoked_at: datetime | None = None
    created_at: datetime
    state: InviteLinkStateOut
    url: str


# --- announcements ---------------------------------------------------------------------------

#: ``product_update`` has an unsubscribe link and skips people who unsubscribed;
#: ``service_notice`` has neither.
AnnouncementKind = Kind
#: Why a person on the preview does not get the email, in order of precedence.
LeftOutReason = Literal[
    "deactivated", "no_email", "suppressed_bounce", "suppressed_complaint", "not_signed_in",
    "unsubscribed",
]
#: A link's size bound; whether a link is allowed is the email layout's rule.
ANNOUNCEMENT_URL_MAX = 2000
#: About 1 MB once decoded, with room for the route to answer with its own size message.
ANNOUNCEMENT_IMAGE_BASE64_MAX = 2_000_000


class DraftAudience(BaseModel):
    """A draft's audience: the same fields as :class:`AudienceIn`, with no rule yet.

    A draft is unfinished, so it may name no one, or both everyone and some ids;
    the send checks the choice.
    """

    model_config = ConfigDict(extra="forbid")

    everyone: bool = False
    cohort_ids: list[uuid.UUID] = Field(default_factory=list, max_length=OPS_BULK_MAX)
    org_ids: list[uuid.UUID] = Field(default_factory=list, max_length=OPS_BULK_MAX)
    user_ids: list[str] = Field(default_factory=list, max_length=OPS_BULK_MAX)


class AudienceIn(DraftAudience):
    """Who an announcement goes to: everyone, or any mix of cohorts, organisations and people.

    With ``everyone`` true the three lists must be empty; with it false at least
    one id is needed.
    """

    @model_validator(mode="after")
    def _one_way(self) -> AudienceIn:
        chosen = bool(self.cohort_ids or self.org_ids or self.user_ids)
        if self.everyone and chosen:
            raise ValueError("an audience of everyone takes no cohort, organisation or person")
        if not self.everyone and not chosen:
            raise ValueError("choose everyone, or at least one cohort, organisation or person")
        return self


class AnnouncementMessageIn(BaseModel):
    """The fields the operator writes. The field rules live in the email layout (422)."""

    model_config = ConfigDict(extra="forbid")

    subject: str = Field(max_length=SUBJECT_MAX)
    body: str = Field(max_length=BODY_MAX)
    button_label: str | None = Field(default=None, max_length=BUTTON_LABEL_MAX)
    button_url: str | None = Field(default=None, max_length=ANNOUNCEMENT_URL_MAX)
    image_url: str | None = Field(default=None, max_length=ANNOUNCEMENT_URL_MAX)
    image_alt: str | None = Field(default=None, max_length=IMAGE_ALT_MAX)


class AnnouncementRecipientsIn(BaseModel):
    """Body of ``POST /api/v1/ops/announcements/recipients``."""

    model_config = ConfigDict(extra="forbid")

    kind: AnnouncementKind
    audience: AudienceIn


class AnnouncementTestIn(AnnouncementMessageIn):
    """Body of ``POST /api/v1/ops/announcements/test``."""

    kind: AnnouncementKind


class AnnouncementSendIn(AnnouncementMessageIn):
    """Body of ``POST /api/v1/ops/announcements``.

    Args:
        fingerprint: The ``fingerprint`` of the preview the operator confirmed.
        draft_id: The draft this send comes from, or ``None``. The draft is
            deleted with the send; when it is already gone the send is refused
            (409 ``draft_gone``) so one draft is never sent twice.
        draft_version: The draft's version the operator last saw; needed with
            ``draft_id``. When someone saved the draft since, the send is
            refused (409 ``draft_changed``).
    """

    kind: AnnouncementKind
    audience: AudienceIn
    fingerprint: str = Field(min_length=1, max_length=128)
    draft_id: uuid.UUID | None = None
    draft_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _draft_needs_version(self) -> AnnouncementSendIn:
        if self.draft_id is not None and self.draft_version is None:
            raise ValueError("a send from a draft needs the draft's version")
        return self


class AnnouncementDraftIn(BaseModel):
    """Body of ``POST /api/v1/ops/announcement-drafts``: the fields, any of them unfinished.

    Only sizes are checked (the same caps as a send); the message rules wait
    for the send. Unset text is an empty string.
    """

    model_config = ConfigDict(extra="forbid")

    kind: AnnouncementKind
    subject: str = Field(default="", max_length=SUBJECT_MAX)
    body: str = Field(default="", max_length=BODY_MAX)
    button_label: str = Field(default="", max_length=BUTTON_LABEL_MAX)
    button_url: str = Field(default="", max_length=ANNOUNCEMENT_URL_MAX)
    image_url: str = Field(default="", max_length=ANNOUNCEMENT_URL_MAX)
    image_alt: str = Field(default="", max_length=IMAGE_ALT_MAX)
    audience: DraftAudience = Field(default_factory=DraftAudience)


class AnnouncementDraftSaveIn(AnnouncementDraftIn):
    """Body of ``PUT /api/v1/ops/announcement-drafts/{draft_id}``.

    Args:
        version: The draft's version the operator last saw; a save against an
            older one is refused (409 ``draft_changed``).
    """

    version: int = Field(ge=1)


class AnnouncementDraftSummaryOut(BaseModel):
    """One draft on the list.

    Args:
        draft_id: The draft.
        subject: Its subject so far (may be empty).
        kind: Product update or service notice.
        updated_by_name: The display name of who saved it last, or ``None`` if unknown.
        updated_at: When it was last saved.
    """

    draft_id: uuid.UUID
    subject: str
    kind: AnnouncementKind
    updated_by_name: str | None
    updated_at: datetime


class AnnouncementDraftOut(AnnouncementDraftSummaryOut):
    """A whole draft, as the create, open and save routes answer.

    Args:
        body: The message text so far.
        button_label: The button's words, or an empty string.
        button_url: The button's link, or an empty string.
        image_url: The picture's address, or an empty string.
        image_alt: The picture's description, or an empty string.
        audience: Who it would go to, as chosen so far.
        version: Goes up by one on every save; send it back with the next save.
    """

    body: str
    button_label: str
    button_url: str
    image_url: str
    image_alt: str
    audience: DraftAudience
    version: int


class AnnouncementRecipientOut(BaseModel):
    """One person on the preview.

    Args:
        user_id: The account.
        name: The display name.
        email: The address, or ``None`` when the account has none.
        organisation: The organisation's name, or ``None``.
        status: ``pending`` (gets the email) or ``left_out``.
        reason: Why they are left out, or ``None``.
    """

    user_id: str
    name: str
    email: str | None
    organisation: str | None
    status: Literal["pending", "left_out"]
    reason: LeftOutReason | None


class AnnouncementRecipientsOut(BaseModel):
    """The preview: counts, each person, and the list's fingerprint.

    Also the ``details`` of the 409 ``recipients_changed`` answer to a send.

    Args:
        chosen: How many people the audience gives.
        will_get: How many of them get the email.
        left_out: How many are left out, by reason (only reasons that occur).
        recipients: Each person once, sorted by ``user_id``.
        fingerprint: A hash of the list; the send must carry it back.
    """

    chosen: int
    will_get: int
    left_out: dict[LeftOutReason, int]
    recipients: list[AnnouncementRecipientOut]
    fingerprint: str


class AnnouncementImageIn(BaseModel):
    """Body of ``POST /api/v1/ops/announcement-images``: a PNG or JPEG, base64, at most 1 MB."""

    model_config = ConfigDict(extra="forbid")

    content_type: Literal["image/png", "image/jpeg"]
    data_base64: str = Field(min_length=1, max_length=ANNOUNCEMENT_IMAGE_BASE64_MAX)


class AnnouncementImageOut(BaseModel):
    """The stored picture's public address, for ``image_url``."""

    url: str


class AnnouncementCreatedOut(BaseModel):
    """Answer to a send: the new announcement's id."""

    announcement_id: uuid.UUID


class AnnouncementCounts(BaseModel):
    """How many recipient rows are in each status."""

    pending: int = 0
    sending: int = 0
    sent: int = 0
    failed: int = 0
    left_out: int = 0


class AnnouncementSummaryOut(BaseModel):
    """One announcement on the list.

    Args:
        announcement_id: The announcement.
        subject: Its subject line.
        kind: Product update or service notice.
        audience_summary: The audience in words ("Everyone", or the names).
        sent_by_name: The operator's display name, or ``None`` if unknown.
        created_at: When it was sent.
        counts: Recipient rows by status.
    """

    announcement_id: uuid.UUID
    subject: str
    kind: AnnouncementKind
    audience_summary: str
    sent_by_name: str | None
    created_at: datetime
    counts: AnnouncementCounts


class AnnouncementsOut(BaseModel):
    """Answer to ``GET /api/v1/ops/announcements``: newest first.

    Args:
        items: Every announcement, newest first.
        from_address: The sender every announcement goes out from, for example
            ``Policy Atlas <updates@example.org>``, or ``None`` when this
            service has no sender settings (it then sends no email).
    """

    items: list[AnnouncementSummaryOut]
    from_address: str | None = None


class AnnouncementResultOut(BaseModel):
    """One person's result on an announcement.

    Args:
        user_id: The account.
        name: The display name now.
        email: The address the email went to (as it was at the send).
        organisation: The organisation's name now, or ``None``.
        status: ``pending``, ``sending`` (the page says "Not confirmed" once
            the send has stopped), ``sent``, ``failed`` or ``left_out``.
        reason: The left-out reason, a short failure code, or ``None``.
        overlay: For a ``sent`` row whose address joined the suppression list
            after the send: ``bounced`` or ``marked_as_spam``. Not stored.
    """

    user_id: str
    name: str
    email: str | None
    organisation: str | None
    status: Literal["pending", "sending", "sent", "failed", "left_out"]
    reason: str | None
    overlay: Literal["bounced", "marked_as_spam"] | None


class AnnouncementDetailOut(AnnouncementSummaryOut):
    """Answer to ``GET /api/v1/ops/announcements/{announcement_id}``.

    Args:
        body: The message text.
        button_label: The button's words, or ``None``.
        button_url: The button's link, or ``None``.
        image_url: The picture's address, or ``None``.
        image_alt: The picture's description, or ``None``.
        recipients: Each person's result, by name.
        suppression_unreadable: True when the suppression list could not be
            read, so no row carries an overlay.
    """

    body: str
    button_label: str | None
    button_url: str | None
    image_url: str | None
    image_alt: str | None
    recipients: list[AnnouncementResultOut]
    suppression_unreadable: bool
