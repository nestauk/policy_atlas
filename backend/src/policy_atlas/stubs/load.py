"""The runner's backend bundle for a load test in stub mode.

In plain words: with ``PA_BACKEND_MODE=stub`` and ``STUB_PROFILE`` set, every
stub model call the runner makes waits as long as a real call of its route
step, reports real-sized token counts and can fail by the fault switches; the
searches return records that point at the test documents, and the fetcher
serves those documents (see :mod:`policy_atlas.stubs.corpus`). With
``STUB_PROFILE`` unset, :func:`load_test_backends` returns ``None`` and the
stubs answer at once, exactly as before.

Each wrapped call builds a new stub instance, as the runner does for each step
today: the stubs record their inputs for tests, and one instance kept for the
life of a process would grow without end in a long load test.
"""

from __future__ import annotations

import inspect
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

import structlog

from policy_atlas.core.embeddings import StubEmbeddingBackend
from policy_atlas.evidence_search.assess.classification_backend import (
    StubClassificationBackend,
)
from policy_atlas.evidence_search.assess.screening_backend import StubScreeningBackend
from policy_atlas.evidence_search.corpus.theme_grouping import StubThemeGroupingBackend
from policy_atlas.evidence_search.extract.extraction_backend import (
    StubExtractionBackend,
    StubICFExtractionBackend,
    StubInterventionsBackend,
)
from policy_atlas.evidence_search.group.group import StubGroupClusteringBackend
from policy_atlas.evidence_search.sourcing.search_generation import (
    StubSearchGenerationBackend,
)
from policy_atlas.evidence_search.synthesis.grounding_judge import StubGroundingJudgeBackend
from policy_atlas.evidence_search.synthesis.synthesis_backend import StubSynthesisBackend
from policy_atlas.options_scoping.reads.reads_backend import StubReadsBackend
from policy_atlas.options_scoping.scoping_backend import StubLonglistBackend
from policy_atlas.runtime.agent_backend import StubAgentBackend
from policy_atlas.runtime.runner import RunnerBackends
from policy_atlas.stubs.corpus import (
    StubDocumentFetcher,
    StubSearchBackend,
    source_from_env,
)
from policy_atlas.stubs.timing import (
    PROFILE_ENV,
    SEED_ENV,
    SLOW_ENV,
    THROTTLE_ENV,
    TIMEOUT_ENV,
    StubClock,
    faults_from_env,
    load_profile,
)
from policy_atlas.theory_of_change.backend import StubTocBackend

log = structlog.get_logger()

#: A method's route step; ``STEP_ARGUMENT`` means "the call's own ``step`` argument";
#: a mapping means "wrap what the method returns with these steps".
type Steps = Mapping[str, str | Mapping[str, str]]
STEP_ARGUMENT = "@step"

_SEARCH_GENERATION: Steps = {
    "generate_queries": "search_generate_queries",
    "reformulate": "search_reformulate",
    "suggest": "search_suggest",
}
_SYNTHESIS: Steps = {
    "propose_sections": "synthesise_propose_sections",
    "write_block_summary": "synthesise_write_block_summary",
    "judge_summary": "synthesise_judge_summary",
    "section_turn": "synthesise_section_turn",
    "repair_section": "synthesise_section_turn",
    "write_key_findings": "synthesise_write_key_findings",
    "write_case_studies": "synthesise_write_case_studies",
    "write_source_note": "synthesise_write_source_note",
    "write_full_report_intro": "synthesise_write_intro",
}
_LONGLIST: Steps = {
    "discover": "longlist_discover",
    "assign": "longlist_assign",
    "discover_themes": "longlist_themes",
    "assign_themes": "longlist_assign_themes",
    "type_options": "longlist_type",
    "constrain": "longlist_constrain",
    "distinct": "longlist_distinct",
    "authority": "longlist_authority",
    "profile_line": "option_profile_line",
    "profile_potential_impact": "option_profile_potential_impact",
    "profile_ambition": "option_profile_ambition",
    "profile_setting": "option_profile_setting",
    "fold": "option_profile_fold",
    "place_sentences": "option_profile_place_sentences",
    "propose_shortlist": "longlist_shortlist",
    "shortlist_note": "shortlist_note",
}
_TOC: Steps = {
    "draft": "toc_draft",
    "draft_stream": "toc_draft",
    "discover": "toc_discover",
    "consolidate": "toc_merge",
    "merge": "toc_merge",
    "pick": "toc_pick",
    "judge": "toc_judge",
    "figures": "toc_figures",
    "choose": "toc_choose",
    "summarise": "toc_summarise",
    "review": "toc_review",
    "sense_check": "toc_sense_check",
    "theory_verdict": "toc_verdict",
    "import_theory": "toc_import",
    "report": "toc_report",
    "report_stream": "toc_report",
}

#: Every stub the runner uses by default, with the route step of each method.
#: The keys are :class:`RunnerBackends` fields.
STUB_STEPS: Mapping[str, tuple[Callable[[], Any], Steps]] = {
    "search_generation": (StubSearchGenerationBackend, _SEARCH_GENERATION),
    "screening": (
        StubScreeningBackend,
        {"screen_envelope": "screen_abstract", "screen_fulltext": "screen_full"},
    ),
    "classification": (StubClassificationBackend, {"classify": "classify_document"}),
    "theme_grouping": (
        StubThemeGroupingBackend,
        {"discover": "characterise_discover", "assign": "characterise_assign"},
    ),
    "extraction": (StubExtractionBackend, {"extract": "extract_iof_findings"}),
    "icf_extraction": (StubICFExtractionBackend, {"extract": "extract_icf_findings"}),
    "interventions": (StubInterventionsBackend, {"extract": "extract_interventions"}),
    "group_clustering": (
        StubGroupClusteringBackend,
        {"for_facet": {"discover": "group_discover", "assign": "group_assign"}},
    ),
    "synthesis": (StubSynthesisBackend, _SYNTHESIS),
    "grounding_judge": (StubGroundingJudgeBackend, {"judge_block": "judge_grounding"}),
    "suggest": (StubAgentBackend, {"suggest_options": "agent_suggest"}),
    "longlist": (StubLonglistBackend, _LONGLIST),
    "reads": (
        StubReadsBackend,
        {"first_read": "first_read", "structured": STEP_ARGUMENT, "analyst_turn": STEP_ARGUMENT},
    ),
    "toc": (StubTocBackend, _TOC),
}


def _returns_usage(method: Callable[..., Any]) -> bool:
    """Whether a stub method returns ``(answer, usage)`` (its annotation says ``UsageResult``)."""
    return str(inspect.signature(method).return_annotation).startswith("UsageResult")


class Timed:
    """A stub whose listed methods take recorded time (see the module docstring).

    Args:
        make: Builds the stub; called for every attribute read.
        steps: Method name to route step (see :data:`Steps`).
        clock: The waits, token counts and faults.
    """

    def __init__(self, make: Callable[[], Any], steps: Steps, clock: StubClock) -> None:
        self._make = make
        self._steps = steps
        self._clock = clock

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._make(), name)
        step = self._steps.get(name)
        if step is None:
            return target
        if not isinstance(step, str):
            inner = step

            def wrap_result(*args: Any, **kwargs: Any) -> Any:
                result = target(*args, **kwargs)
                return Timed(lambda: result, inner, self._clock)

            return wrap_result
        usage = _returns_usage(target)

        def timed_call(*args: Any, **kwargs: Any) -> Any:
            route_step = kwargs["step"] if step == STEP_ARGUMENT else step
            return self._clock.model_call(
                route_step, lambda: target(*args, **kwargs), usage=usage
            )

        return timed_call


class TimedEmbedding:
    """The stub embedder, waiting as long as a real embedding request (``embed``)."""

    mode = "stub"

    def __init__(self, clock: StubClock) -> None:
        self._clock = clock
        self._inner = StubEmbeddingBackend()

    def embed_texts(self, texts: list[str], *, kind: Any = "document") -> list[list[float]]:
        """Wait, then return the stub's vectors (see ``StubEmbeddingBackend``)."""
        self._clock.wait("embed")
        return self._inner.embed_texts(texts, kind=kind)


def load_test_backends(
    env: Mapping[str, str] | None = None,
    *,
    sleep: Callable[[float], None] | None = None,
) -> RunnerBackends | None:
    """Build the load-test bundle when ``STUB_PROFILE`` is set.

    Args:
        env: The environment (``os.environ`` by default).
        sleep: Replaces ``time.sleep`` for every wait; tests pass one that only records.

    Returns:
        The bundle, or ``None`` when ``STUB_PROFILE`` is unset (the stubs then
        answer at once, as before).

    Raises:
        ValueError: A switch or the profile is wrong, or a fault switch is set
            without ``STUB_PROFILE``; the message names it, and the process
            does not start.
    """
    env = os.environ if env is None else env
    faults = faults_from_env(env)
    path = env.get(PROFILE_ENV, "").strip()
    if not path:
        for name in (THROTTLE_ENV, TIMEOUT_ENV, SLOW_ENV):
            if env.get(name, "").strip():
                raise ValueError(f"{name} needs {PROFILE_ENV} to be set as well")
        return None
    seed_raw = env.get(SEED_ENV, "").strip()
    if seed_raw and not seed_raw.lstrip("-").isdigit():
        raise ValueError(f"{SEED_ENV} must be a whole number, got {seed_raw!r}")
    clock_kwargs: dict[str, Any] = {} if sleep is None else {"sleep": sleep}
    clock = StubClock(
        load_profile(Path(path)),
        faults,
        seed=int(seed_raw) if seed_raw else None,
        **clock_kwargs,
    )
    source = source_from_env(env)
    stubs = {
        field: cast(Any, Timed(make, steps, clock))
        for field, (make, steps) in STUB_STEPS.items()
    }
    log.info("stubs.load_test_backends", profile=path, faults=faults, documents=source)
    return RunnerBackends(
        **stubs,
        embedding=TimedEmbedding(clock),
        search_backends=[
            StubSearchBackend("openalex", source, clock),
            StubSearchBackend("overton", source, clock),
        ],
        document_fetcher=StubDocumentFetcher(source, clock),
    )
