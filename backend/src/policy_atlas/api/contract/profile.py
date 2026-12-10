"""Onboarding profile contract: the answers a user gives at first access.

The profile lets user research cut feedback by where the user works, by role
and by the uses of Policy Atlas. It is a profile, not a feedback event.

The workplace and the role are free text, stored as the user typed them. No
route offers a list of workplaces: the names of the organisations that have
accounts are not shown to users. The uses and the government profession are
stable codes. Their labels live in one frontend file
(``frontend/src/lib/onboardingOptions.ts``) and are not stored, so a revised
label does not change stored data.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: Upper bound keeps a PUT from accepting arbitrarily large strings.
PROFILE_TEXT_MAX = 200

#: The uses of Policy Atlas. ``j1`` to ``j7`` are the brief's J1 to J7. The
#: same codes, in the same order, as ``PROFILE_JOBS`` in ``core/schema.py``.
ProfileJob = Literal["j1", "j2", "j3", "j4", "j5", "j6", "j7", "other", "not_sure"]
ProfileSource = Literal["signup", "migration", "waitlist"]
#: The government professions (GOV.UK, "Government professions"): the same
#: codes, in the same order, as ``PROFILE_PROFESSIONS`` in ``core/schema.py``.
#: ``none`` is the answer "No profession". Null means no answer.
ProfileProfession = Literal[
    "none",
    "operational_delivery",
    "policy",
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
]


class UserProfileIn(BaseModel):
    """Inbound body for ``PUT /api/v1/me/profile``.

    The first three questions (the workplace, the role and the uses) are
    required. ``jobs_other``, ``profession`` and ``panel_opt_in`` are optional.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    department: str = Field(
        min_length=1,
        max_length=PROFILE_TEXT_MAX,
        description="Where the user works, as typed. Free text.",
    )
    role: str = Field(
        min_length=1,
        max_length=PROFILE_TEXT_MAX,
        description="The user's role, as typed. Free text.",
    )
    jobs: list[ProfileJob] = Field(
        min_length=1,
        max_length=len(get_args(ProfileJob)),
        description="The uses that the user picked. One or more.",
    )
    jobs_other: str | None = Field(
        default=None,
        max_length=PROFILE_TEXT_MAX,
        description="What the user typed for the use ``other``. Free text. Optional.",
    )
    profession: ProfileProfession | None = Field(
        default=None,
        description=(
            "The user's government profession. ``none`` is the answer "
            '"No profession". Null: no answer. Optional.'
        ),
    )
    panel_opt_in: bool | None = None

    @field_validator("jobs")
    @classmethod
    def _drop_repeats(cls, jobs: list[ProfileJob]) -> list[ProfileJob]:
        """Keep the first of each use, in the order given.

        Args:
            jobs: The validated uses.

        Returns:
            The uses with no repeats.
        """
        return list(dict.fromkeys(jobs))

    @model_validator(mode="after")
    def _keep_typed_use_only_with_other(self) -> Self:
        """Store the typed use only when ``other`` is picked and the text is not blank.

        Returns:
            The body, with ``jobs_other`` null in every other case.
        """
        if "other" not in self.jobs or not self.jobs_other:
            self.jobs_other = None
        return self


class UserProfileOut(BaseModel):
    """The caller's onboarding profile. Every field is null before the first answer."""

    department: str | None = None
    role: str | None = None
    jobs: list[ProfileJob] | None = None
    jobs_other: str | None = None
    profession: ProfileProfession | None = None
    panel_opt_in: bool | None = None
    source: ProfileSource | None = None
    completed_at: datetime | None = None
    skipped_once_at: datetime | None = None
