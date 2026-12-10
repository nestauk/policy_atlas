"""Make synthetic tasks and in-app feedback data for the feedback tutorial.

The data stands in for 13 weeks of use by two government departments with 100
users each. Nothing in it is real. The department names are examples, and the
difference between the two departments is written into ``DEPARTMENTS`` below.

Three files have the columns of the real tables in ``policy_atlas.core.schema``
(``user_profile``, ``feedback_event``, ``missing_paper_resolution``), so the
analysis in ``feedback_insights.ipynb`` also runs on real data. ``tasks.csv`` is
not a real table: it is one row per task with its one run and one report, plus
the two counts that the analysis divides by (claims and references).

Not made: ``screening_override`` events. The tutorial does not use them.

Usage (from ``backend/``)::

    uv run python tutorials/synthetic_feedback.py

Output: four CSV files in ``tutorials/data/synthetic_feedback/``. The same
``SEED`` always gives the same data.
"""

from __future__ import annotations

import itertools
import json
import logging
import math
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_args

import numpy as np
import pandas as pd

from policy_atlas.api.contract.feedback import CitationFlagReason, UseIntentChangeReason
from policy_atlas.core.schema import (
    FEEDBACK_KINDS,
    FEEDBACK_SURFACES,
    FEEDBACK_TOGGLE_KINDS,
    PROFILE_JOBS,
    PROFILE_SOURCES,
)

log = logging.getLogger(__name__)

Row = dict[str, Any]

SEED = 62
OUT_DIR = Path(__file__).parent / "data" / "synthetic_feedback"
START = datetime(2026, 8, 24, tzinfo=UTC)  # a Monday
WEEKS = 13
USERS_PER_DEPARTMENT = 100
PA_VERSION = "0.1.0"

#: The ways that users type each department (the profile field is free text),
#: and a shift of report quality that gives the tutorial a difference to find.
DEPARTMENTS: dict[str, dict[str, Any]] = {
    "Department for Education": {
        "spellings": ("Department for Education", "DfE", "Dept for Education", "dfe "),
        "quality_shift": 0.0,
    },
    "Department of Health and Social Care": {
        "spellings": (
            "Department of Health and Social Care",
            "DHSC",
            "Dept of Health & Social Care",
            "dhsc",
        ),
        "quality_shift": -0.35,
    },
}
SPELLING_WEIGHTS = (0.55, 0.3, 0.1, 0.05)
ROLES = ("Policy adviser", "Senior policy adviser", "Analyst", "Economist", "Researcher")
QUESTIONS = (
    "What works to reduce persistent absence?",
    "Which interventions cut waiting times for elective care?",
    "What is the evidence on tutoring for disadvantaged pupils?",
    "How effective are community health checks?",
    "What works to keep staff in the workforce?",
    "Which early years programmes improve later outcomes?",
)

# A user: how many tasks a week, how often they give feedback (0 to 1), and how
# strict they are when they judge a report.
# The floor makes sure that each user has tasks: all 200 users use the app.
TASKS_PER_WEEK_FLOOR = 0.4
TASKS_PER_WEEK_SHAPE, TASKS_PER_WEEK_SCALE = 2.0, 0.3  # gamma: a mean of 0.6
ENGAGEMENT_ALPHA, ENGAGEMENT_BETA = 2.0, 3.0  # beta: a mean of 0.4
STRICTNESS_SD = 0.5
PANEL_OPT_IN_RATE = 0.3

# A report: its latent quality is a standard normal draw, plus a gain for each
# week (the product gets better), plus the department shift, minus the user's
# strictness. The use-intent answer comes from the two thresholds.
QUALITY_GAIN_PER_WEEK = 0.06
AS_IS_QUALITY = 0.6
WITH_EDITS_QUALITY = -0.5
CLAIMS_PER_REPORT = (20, 60)
REFERENCES_PER_REPORT = (8, 30)

# How often each kind of feedback is given.
USE_INTENT_BASE_RATE = 0.2
USE_INTENT_ENGAGEMENT_RATE = 0.7
DISMISS_RATE = 0.15
CLAIM_FLAG_RATE = 0.08  # per claim, times engagement, times the report's problem level
CITATION_FLAG_RATE = 0.25  # per reference, times engagement
NOT_RELEVANT_BASE_RATE = 0.15
NOT_RELEVANT_PROBLEM_RATE = 0.5
CITATION_REASON_RATE = 0.6
MISSING_PAPER_RATE = 0.5  # mean per report, times engagement, times problem level
PROBLEM_REPORT_RATE = 0.05  # per task
PROBLEM_NO_RUN_RATE = 0.15
RESUBMIT_RATE = 0.06  # a toggle answer that the user sent again

CLAIM_REASON_WEIGHTS = {"wrong": 0.2, "overstated": 0.45, "unsupported": 0.35}
CLAIM_TIER_WEIGHTS = {
    "tier_1": 0.15,
    "tier_2": 0.3,
    "tier_3": 0.3,
    "tier_4": 0.1,
    "unsupported_mis_cited": 0.15,
}
PROBLEM_KIND_WEIGHTS = {"error": 0.25, "stalled": 0.3, "unusable": 0.3, "other": 0.15}
FAILURE_STAGE_WEIGHTS = {
    "not_retrieved": 0.4,
    "screened_out_s1": 0.2,
    "screened_out_s2": 0.1,
    "not_selected": 0.1,
    "not_cited": 0.08,
    "unresolved": 0.07,
    "cited": 0.05,
}


def new_id(rng: np.random.Generator) -> str:
    """Make a random UUID from the seeded generator.

    Args:
        rng: The seeded random generator.

    Returns:
        A version 4 UUID as text.
    """
    return str(uuid.UUID(bytes=rng.bytes(16), version=4))


def weighted(rng: np.random.Generator, weights: dict[str, float]) -> str:
    """Pick one key of a dictionary with the probability of its value.

    Args:
        rng: The seeded random generator.
        weights: The options and their probabilities, which add up to 1.

    Returns:
        The picked key.
    """
    return str(rng.choice(list(weights), p=list(weights.values())))


def make_users(rng: np.random.Generator) -> tuple[list[Row], dict[str, Row]]:
    """Make the onboarding profile and the hidden traits of each user.

    Args:
        rng: The seeded random generator.

    Returns:
        The ``user_profile`` rows, and the traits of each user by ``user_id``.
        The traits control the user's tasks and feedback. They are not written
        to a file, because the real tables do not hold them.
    """
    profiles, traits = [], {}
    for department in DEPARTMENTS.values():
        for _ in range(USERS_PER_DEPARTMENT):
            user_id = new_id(rng)
            jobs = rng.choice(PROFILE_JOBS, size=rng.integers(1, 3), replace=False)
            profiles.append(
                {
                    "user_id": user_id,
                    "department": str(rng.choice(department["spellings"], p=SPELLING_WEIGHTS)),
                    "role": str(rng.choice(ROLES)),
                    "jobs": jobs.tolist(),
                    "panel_opt_in": bool(rng.random() < PANEL_OPT_IN_RATE),
                    "source": str(rng.choice(PROFILE_SOURCES)),
                    "completed_at": START - timedelta(days=int(rng.integers(1, 8))),
                    "skipped_once_at": None,
                }
            )
            traits[user_id] = {
                "quality_shift": department["quality_shift"],
                "tasks_per_week": TASKS_PER_WEEK_FLOOR
                + rng.gamma(TASKS_PER_WEEK_SHAPE, TASKS_PER_WEEK_SCALE),
                "engagement": rng.beta(ENGAGEMENT_ALPHA, ENGAGEMENT_BETA),
                "strictness": rng.normal(0, STRICTNESS_SD),
            }
    return profiles, traits


def make_task(rng: np.random.Generator, user_id: str, week: int) -> Row:
    """Make one task with its one run and one report.

    Args:
        rng: The seeded random generator.
        user_id: The owner of the task.
        week: The week of the task, from 0.

    Returns:
        One row of ``tasks.csv``. The task starts on a working day, between
        08:00 and 18:00 UTC.
    """
    return {
        "task_id": new_id(rng),
        "user_id": user_id,
        "capability_run_id": new_id(rng),
        "artefact_id": new_id(rng),
        "trace_id": rng.bytes(16).hex(),
        "question": str(rng.choice(QUESTIONS)),
        "created_at": START
        + timedelta(
            days=week * 7 + int(rng.integers(5)),
            minutes=int(rng.integers(8 * 60, 18 * 60)),
        ),
        "n_claims": int(rng.integers(*CLAIMS_PER_REPORT, endpoint=True)),
        "n_references": int(rng.integers(*REFERENCES_PER_REPORT, endpoint=True)),
    }


def feedback_rows(
    rng: np.random.Generator,
    task: Row,
    *,
    kind: str,
    surface: str,
    target_type: str,
    target_id: str,
    payload: Row,
) -> list[Row]:
    """Make the ``feedback_event`` row or rows of one piece of feedback.

    The API never deletes a row. When a user sends a toggle kind again, the
    API retracts the active row and adds a new one. So a toggle kind sometimes
    gets two rows here: an earlier, retracted one and the active one.

    Args:
        rng: The seeded random generator.
        task: The task that the feedback is about (a row of ``tasks.csv``).
        kind: The feedback kind.
        surface: Where in the UI the feedback was given.
        target_type: The type of artefact that the feedback is about.
        target_id: The id of that artefact.
        payload: The kind-specific fields.

    Returns:
        One row, or two rows for a toggle kind that the user sent again. The
        feedback is given 20 minutes to 8 hours after the task starts.
    """
    created_at = task["created_at"] + timedelta(minutes=int(rng.integers(20, 480)))
    row = {
        "feedback_event_id": new_id(rng),
        "user_id": task["user_id"],
        "capability_run_id": task["capability_run_id"],
        "trace_id": task["trace_id"],
        "surface": surface,
        "kind": kind,
        "target_type": target_type,
        "target_id": target_id,
        "payload": payload,
        "pa_version": PA_VERSION,
        "created_at": created_at,
        "retracted_at": None,
    }
    if kind not in FEEDBACK_TOGGLE_KINDS or rng.random() >= RESUBMIT_RATE:
        return [row]
    first = {
        **row,
        "feedback_event_id": new_id(rng),
        "created_at": created_at - timedelta(minutes=2),
        "retracted_at": created_at,
    }
    return [first, row]


def use_intent_rows(
    rng: np.random.Generator, task: Row, quality: float, engagement: float
) -> list[Row]:
    """Make the answer to "Would you use this report in your work?", if any.

    Args:
        rng: The seeded random generator.
        task: The task.
        quality: The latent quality of the report.
        engagement: How often the user gives feedback (0 to 1).

    Returns:
        No rows when the user did not answer, else the answer's rows.
    """
    if rng.random() >= USE_INTENT_BASE_RATE + USE_INTENT_ENGAGEMENT_RATE * engagement:
        return []
    if rng.random() < DISMISS_RATE:
        answer = "dismissed"
    elif quality > AS_IS_QUALITY:
        answer = "as_is"
    elif quality > WITH_EDITS_QUALITY:
        answer = "with_edits"
    else:
        answer = "no"
    payload: Row = {"use_intent": answer}
    if answer in ("with_edits", "no"):
        reasons = rng.choice(
            get_args(UseIntentChangeReason), size=rng.integers(0, 3), replace=False
        )
        if len(reasons) > 0:
            payload["change_reasons"] = reasons.tolist()
    rows = feedback_rows(
        rng,
        task,
        kind="use_intent",
        surface="report_key_findings",
        target_type="report",
        target_id=task["artefact_id"],
        payload=payload,
    )
    for row in rows:
        row["payload"] = {
            **payload,
            "shown_at": (row["created_at"] - timedelta(seconds=40)).isoformat(),
            "answered_at": row["created_at"].isoformat(),
        }
    return rows


def claim_flag_rows(
    rng: np.random.Generator, task: Row, problem: float, engagement: float
) -> list[Row]:
    """Make the flags on the claims of one report.

    Args:
        rng: The seeded random generator.
        task: The task.
        problem: The problem level of the report (0 to 1, high is bad).
        engagement: How often the user gives feedback (0 to 1).

    Returns:
        The rows of each flagged claim. Each flag is on a different claim.
    """
    rows = []
    flagged = rng.binomial(task["n_claims"], engagement * CLAIM_FLAG_RATE * problem)
    for _ in range(flagged):
        citation_ids = [new_id(rng) for _ in range(rng.integers(1, 4))]
        reason = weighted(rng, CLAIM_REASON_WEIGHTS)
        tier = weighted(rng, CLAIM_TIER_WEIGHTS)
        failing = (
            citation_ids[: rng.integers(1, len(citation_ids) + 1)]
            if reason == "unsupported"
            else []
        )
        payload = {
            "reason": reason,
            "failing_citation_ids": failing,
            "provenance_viewed": citation_ids[: rng.integers(len(citation_ids) + 1)],
            "section_id": new_id(rng),
            "citation_ids": sorted(citation_ids),
            "claim_tier": tier,
            "judge_verdict": {"verdict": tier},
        }
        rows += feedback_rows(
            rng,
            task,
            kind="claim_flag",
            surface="report_claim_sidebar",
            target_type="claim",
            target_id=new_id(rng),
            payload=payload,
        )
    return rows


def citation_flag_rows(
    rng: np.random.Generator, task: Row, problem: float, engagement: float
) -> list[Row]:
    """Make the "Useful" and "Not relevant" flags on the references of one report.

    Args:
        rng: The seeded random generator.
        task: The task.
        problem: The problem level of the report (0 to 1, high is bad).
        engagement: How often the user gives feedback (0 to 1).

    Returns:
        The rows of each flagged reference. Each flag is on a different document.
    """
    rows = []
    flagged = rng.binomial(task["n_references"], engagement * CITATION_FLAG_RATE)
    not_relevant_rate = NOT_RELEVANT_BASE_RATE + NOT_RELEVANT_PROBLEM_RATE * problem
    for _ in range(flagged):
        document = {
            "backend": "openalex",
            "backend_record_id": f"W{rng.integers(10**9, 5 * 10**9)}",
        }
        payload: Row = {"action": "useful", "document": document}
        if rng.random() < not_relevant_rate:
            payload["action"] = "not_relevant"
            if rng.random() < CITATION_REASON_RATE:
                payload["reason"] = str(rng.choice(get_args(CitationFlagReason)))
        rows += feedback_rows(
            rng,
            task,
            kind="citation_flag",
            surface=str(rng.choice(("report_references", "sources_all"))),
            target_type="document",
            target_id=new_id(rng),
            payload=payload,
        )
    return rows


def missing_paper_rows(
    rng: np.random.Generator, task: Row, problem: float, engagement: float
) -> list[Row]:
    """Make the "A paper I expected is missing" reports on one report.

    Args:
        rng: The seeded random generator.
        task: The task.
        problem: The problem level of the report (0 to 1, high is bad).
        engagement: How often the user gives feedback (0 to 1).

    Returns:
        One row for each missing paper.
    """
    rows = []
    for _ in range(rng.poisson(engagement * MISSING_PAPER_RATE * problem)):
        rows += feedback_rows(
            rng,
            task,
            kind="missing_paper",
            surface=str(rng.choice(("report_foot", "sources_tab"))),
            target_type="run",
            target_id=task["capability_run_id"],
            payload={
                "raw_input": f"10.5555/synthetic.{rng.integers(10**6)}",
                "query_text": task["question"],
            },
        )
    return rows


def problem_report_rows(rng: np.random.Generator, task: Row) -> list[Row]:
    """Make the "Report a problem" record of one task, if any.

    Args:
        rng: The seeded random generator.
        task: The task.

    Returns:
        No rows, or one row. Some reports have no run: the user sent them
        from a page with no task open.
    """
    if rng.random() >= PROBLEM_REPORT_RATE:
        return []
    (row,) = feedback_rows(
        rng,
        task,
        kind="problem_report",
        surface="app_header",
        target_type="run",
        target_id=task["capability_run_id"],
        payload={
            "problem_kind": weighted(rng, PROBLEM_KIND_WEIGHTS),
            "page": f"/tasks/{task['task_id']}",
            "description": "",
            "client": {"browser": "synthetic", "time": task["created_at"].isoformat()},
        },
    )
    if rng.random() < PROBLEM_NO_RUN_RATE:
        row |= {"capability_run_id": None, "trace_id": None, "target_id": None}
        row["payload"]["page"] = "/tasks"
    return [row]


def make_tasks_and_feedback(
    rng: np.random.Generator, traits: dict[str, Row]
) -> tuple[list[Row], list[Row]]:
    """Make each user's tasks for each week, and the feedback on each task.

    Args:
        rng: The seeded random generator.
        traits: The hidden traits of each user, from :func:`make_users`.

    Returns:
        The rows of ``tasks.csv`` and the ``feedback_event`` rows.
    """
    tasks, events = [], []
    for (user_id, trait), week in itertools.product(traits.items(), range(WEEKS)):
        for _ in range(rng.poisson(trait["tasks_per_week"])):
            task = make_task(rng, user_id, week)
            quality = (
                QUALITY_GAIN_PER_WEEK * week
                + trait["quality_shift"]
                - trait["strictness"]
                + rng.normal()
            )
            # The problem level: 0.5 for an average report, near 1 for a bad one.
            problem = 1 / (1 + math.exp(quality))
            engagement = trait["engagement"]
            tasks.append(task)
            events += use_intent_rows(rng, task, quality, engagement)
            events += claim_flag_rows(rng, task, problem, engagement)
            events += citation_flag_rows(rng, task, problem, engagement)
            events += missing_paper_rows(rng, task, problem, engagement)
            events += problem_report_rows(rng, task)
    return tasks, events


def make_resolutions(rng: np.random.Generator, events: list[Row]) -> list[Row]:
    """Make the resolver's answer for each missing-paper record.

    Args:
        rng: The seeded random generator.
        events: The ``feedback_event`` rows.

    Returns:
        One ``missing_paper_resolution`` row for each ``missing_paper`` event.
    """
    resolutions = []
    for event in events:
        if event["kind"] != "missing_paper":
            continue
        stage = weighted(rng, FAILURE_STAGE_WEIGHTS)
        resolved = stage != "unresolved"
        resolutions.append(
            {
                "feedback_event_id": event["feedback_event_id"],
                "resolved_id": f"https://openalex.org/W{rng.integers(10**9, 5 * 10**9)}"
                if resolved
                else None,
                "failure_stage": stage,
                "resolver_confidence": round(rng.uniform(0.8, 1.0), 2) if resolved else None,
                "resolved_at": event["created_at"] + timedelta(seconds=1),
            }
        )
    return resolutions


def check_tables(
    profiles: pd.DataFrame,
    tasks: pd.DataFrame,
    events: pd.DataFrame,
    resolutions: pd.DataFrame,
) -> None:
    """Check that the data obeys the rules that the real database enforces.

    Args:
        profiles: The ``user_profile`` rows.
        tasks: The rows of ``tasks.csv``.
        events: The ``feedback_event`` rows.
        resolutions: The ``missing_paper_resolution`` rows.

    Raises:
        AssertionError: When a rule is broken.
    """
    assert len(profiles) == USERS_PER_DEPARTMENT * len(DEPARTMENTS)
    assert set(tasks["user_id"]) == set(profiles["user_id"])
    assert set(events["kind"]) <= set(FEEDBACK_KINDS)
    assert set(events["surface"]) <= set(FEEDBACK_SURFACES)
    assert events["created_at"].max() < START + timedelta(weeks=WEEKS)
    # The unique index `uq_feedback_event_active_toggle`.
    active_toggles = events[
        events["retracted_at"].isna() & events["kind"].isin(FEEDBACK_TOGGLE_KINDS)
    ]
    assert not active_toggles.duplicated(["user_id", "target_id", "kind"]).any()
    missing_ids = events.loc[events["kind"] == "missing_paper", "feedback_event_id"]
    assert sorted(missing_ids) == sorted(resolutions["feedback_event_id"])


def main() -> None:
    """Make the four tables, check them, and write them as CSV files."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    rng = np.random.default_rng(SEED)
    profile_rows, traits = make_users(rng)
    task_rows, event_rows = make_tasks_and_feedback(rng, traits)
    tables = {
        "user_profile": pd.DataFrame(profile_rows),
        "tasks": pd.DataFrame(task_rows),
        "feedback_event": pd.DataFrame(event_rows),
        "missing_paper_resolution": pd.DataFrame(make_resolutions(rng, event_rows)),
    }
    check_tables(*tables.values())
    # A CSV cell cannot hold a list or a dictionary, so these two are JSON text.
    tables["user_profile"]["jobs"] = tables["user_profile"]["jobs"].map(json.dumps)
    tables["feedback_event"]["payload"] = tables["feedback_event"]["payload"].map(json.dumps)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        table.to_csv(OUT_DIR / f"{name}.csv", index=False)
        log.info("%s: %s rows", name, f"{len(table):,}")
    log.info("written to %s", OUT_DIR)


if __name__ == "__main__":
    main()
