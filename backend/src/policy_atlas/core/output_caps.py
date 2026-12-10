"""The output cap of every model call site, in one table.

In plain terms: each model call asks the provider to stop after at most so
many output tokens (the "output cap", ``max_output_tokens`` in the Responses
vocabulary). The provider reserves quota for the whole cap while the call
runs, so a cap far above what a site ever writes holds quota it never uses.
This table lists each site's cap so they can be read and compared in one
place. A site is named by the constant its code reads (module and name, under
``policy_atlas``).

Most sites with enough traced calls have a cap set from measured output: at
most twice the largest output seen at that site, reasoning tokens included.
Three of them keep their earlier cap: the two extraction steps, because the
stored extraction memo key includes the cap and a new cap would extract every
stored document again, and search generation, because its one cap serves
several steps and providers of which only one was measured. Every other site
keeps its earlier cap. The constants in each module carry the
values (most sit in prompt files whose text is hash-pinned); a test keeps
every constant equal to its row here.
"""

from __future__ import annotations

#: Site (``module.CONSTANT``, or a plain name for a site with no cap) to its cap.
OUTPUT_CAPS: dict[str, int | None] = {
    "evidence_search.assess.classify_prompt.CLASSIFY_MAX_OUTPUT_TOKENS": 3_500,
    "evidence_search.assess.screen_prompt.SCREEN_MAX_OUTPUT_TOKENS": 2_048,
    "evidence_search.extract.finding_vetter.FINDING_VETTER_MAX_OUTPUT_TOKENS": 32_768,
    "evidence_search.extract.finding_vetter.ICF_FINDING_VETTER_MAX_OUTPUT_TOKENS": 32_768,
    "evidence_search.extract.icf_prompt.ICF_EXTRACT_MAX_OUTPUT_TOKENS": 32_768,
    "evidence_search.extract.interventions_prompt.INTERVENTIONS_MAX_OUTPUT_TOKENS": 8_192,
    "evidence_search.extract.iof_prompt.EXTRACT_MAX_OUTPUT_TOKENS": 32_768,
    "evidence_search.extract.relevance_prompt.RELEVANCE_MAX_OUTPUT_TOKENS": 4_096,
    "evidence_search.sourcing.search_prompts.SEARCH_GEN_MAX_OUTPUT_TOKENS": 8_192,
    "options_scoping.assess.chain_repair_prompt.OPTION_CHAIN_REPAIR_MAX_OUTPUT_TOKENS": 4_000,
    "options_scoping.assess.map_prompt.OPTION_MAP_MAX_OUTPUT_TOKENS": 12_000,
    "options_scoping.assess.page_prompt.OPTION_PAGE_MAX_OUTPUT_TOKENS": 32_000,
    "options_scoping.assess.placement_prompt.OPTION_PLACEMENT_MAX_OUTPUT_TOKENS": 1_400,
    "options_scoping.assess.preferences_prompt.OPTION_PREFERENCES_MAX_OUTPUT_TOKENS": 3_000,
    "options_scoping.assess.report_prompt.SCOPING_REPORT_MAX_OUTPUT_TOKENS": 32_000,
    "options_scoping.assess.scheme_ledger_prompt.SCHEME_LEDGER_MAX_OUTPUT_TOKENS": 16_000,
    "options_scoping.assess.screen_prompt.OPTION_SCREEN_MAX_OUTPUT_TOKENS": 3_400,
    "options_scoping.assess.search_plan_prompt.OPTION_SEARCH_PLAN_MAX_OUTPUT_TOKENS": 8_000,
    "options_scoping.baseline.ledger_prompt.MEASURES_LEDGER_MAX_OUTPUT_TOKENS": 16_000,
    "options_scoping.baseline.search_plan_prompt.BASELINE_SEARCH_PLAN_MAX_OUTPUT_TOKENS": 6_000,
    "options_scoping.baseline.write_prompt.BASELINE_WRITE_MAX_OUTPUT_TOKENS": 32_000,
    "options_scoping.constrain.constrain_prompt.AUTHORITY_MAX_OUTPUT_TOKENS": 18_432,
    "options_scoping.constrain.constrain_prompt.CONSTRAIN_MAX_OUTPUT_TOKENS": 18_432,
    "options_scoping.constrain.constrain_prompt.DISTINCT_MAX_OUTPUT_TOKENS": 18_432,
    "options_scoping.longlist.longlist_cluster_prompt.ASSIGNMENT_MAX_OUTPUT_TOKENS": 13_000,
    "options_scoping.longlist.longlist_cluster_prompt.DISCOVERY_MAX_OUTPUT_TOKENS": 16_384,
    "options_scoping.option_profile.lever_typing_prompt.LEVER_TYPING_MAX_OUTPUT_TOKENS": 16_384,
    "options_scoping.option_profile.option_profile_prompt.OPTION_PROFILE_MAX_OUTPUT_TOKENS": 18_432,
    "options_scoping.option_profile.place_sentences_prompt.PLACE_SENTENCES_MAX_OUTPUT_TOKENS": (
        8_192
    ),
    "options_scoping.reads.analyst_prompt.ANALYST_MAX_OUTPUT_TOKENS": 16_000,
    "options_scoping.reads.first_read_prompt.FIRST_READ_MAX_OUTPUT_TOKENS": 24_000,
    "options_scoping.reads.repair_prompt.WRITTEN_REPAIR_MAX_OUTPUT_TOKENS": 8_000,
    "options_scoping.scoping_backend.FOLDING_MAX_OUTPUT_TOKENS": 16_000,
    "options_scoping.shortlist.shortlist_note_prompt.SHORTLIST_NOTE_MAX_OUTPUT_TOKENS": 400,
    "options_scoping.shortlist.shortlist_prompt.SHORTLIST_MAX_OUTPUT_TOKENS": 4_096,
    "options_scoping.status.longlist_status_prompt.LONGLIST_STATUS_MAX_OUTPUT_TOKENS": 8_000,
    "options_scoping.suggest.suggest_prompt.SUGGEST_MAX_OUTPUT_TOKENS": 16_384,
    "options_scoping.theme.theme_prompt.THEME_MAX_OUTPUT_TOKENS": 8_192,
    "runtime.agent_prompt.ROUTER_MAX_OUTPUT_TOKENS": 8_192,
    "runtime.agent_prompt.WATCH_DECISION_MAX_OUTPUT_TOKENS": 8_192,
    "runtime.agent_prompt.WATCH_TRIAGE_MAX_OUTPUT_TOKENS": 1_024,
    "runtime.chat_prompt.CHAT_MAX_OUTPUT_TOKENS": 4_096,
    "runtime.gate_sort_prompt.GATE_SORT_MAX_OUTPUT_TOKENS": 1_024,
    "runtime.longlist_verbs_prompt.LONGLIST_VERBS_MAX_OUTPUT_TOKENS": 1_024,
    "runtime.option_design_prompt.OPTION_DESIGN_MAX_OUTPUT_TOKENS": 4_096,
    "runtime.task_agent_prompt.PLANNER_MAX_OUTPUT_TOKENS": 4_100,
    "runtime.task_agent_scoping_prompt.SCOPING_MAX_OUTPUT_TOKENS": 18_432,
    "runtime.task_agent_toc_prompt.TOC_TASK_AGENT_MAX_OUTPUT_TOKENS": 16_384,
    "runtime.title_prompt.TITLE_MAX_OUTPUT_TOKENS": 64,
    "theory_of_change.check.choose_prompt.TOC_CHOOSE_MAX_OUTPUT_TOKENS": 12_000,
    "theory_of_change.check.discover_prompt.TOC_CONSOLIDATE_MAX_OUTPUT_TOKENS": 12_000,
    "theory_of_change.check.discover_prompt.TOC_DISCOVER_MAX_OUTPUT_TOKENS": 12_000,
    "theory_of_change.check.figures_prompt.TOC_FIGURES_MAX_OUTPUT_TOKENS": 4_000,
    "theory_of_change.check.judge_prompt.TOC_JUDGE_MAX_OUTPUT_TOKENS": 4_000,
    "theory_of_change.check.merge_prompt.TOC_MERGE_MAX_OUTPUT_TOKENS": 16_000,
    "theory_of_change.check.pick_prompt.TOC_PICK_MAX_OUTPUT_TOKENS": 4_000,
    "theory_of_change.check.summary_prompt.TOC_SUMMARY_MAX_OUTPUT_TOKENS": 24_000,
    "theory_of_change.draft_prompt.TOC_DRAFT_MAX_OUTPUT_TOKENS": 32_000,
    "theory_of_change.import_prompt.TOC_IMPORT_MAX_OUTPUT_TOKENS": 16_000,
    "theory_of_change.plausibility_prompt.PLAUSIBILITY_MAX_OUTPUT_TOKENS": 4_000,
    "theory_of_change.report_prompt.TOC_REPORT_MAX_OUTPUT_TOKENS": 12_000,
    "theory_of_change.review_prompt.TOC_REVIEW_MAX_OUTPUT_TOKENS": 8_000,
    "evidence_search.synthesis.synthesis_backend.SYNTHESIS_MAX_OUTPUT_TOKENS": 4_800,
    "evidence_search.corpus.ranking.RERANK_MAX_OUTPUT_TOKENS": 6_100,
    "evidence_search.synthesis.grounding_judge.JUDGE_MAX_OUTPUT_TOKENS": 5_800,
    # A site that sets no cap: the provider's default applies.
    "evidence_search.group.group_clustering": None,
    "evidence_search.corpus.theme_grouping.THEME_GROUPING_MAX_OUTPUT_TOKENS": 6_700,
}
