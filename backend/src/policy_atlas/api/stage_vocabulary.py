"""The one source of run-progress copy: stage labels, blurbs, card rows, verbs, counts.

Every word a run page shows about a stage comes from this
module. The client has no stage copy of its own; it renders the labels the
frames and the plan steps carry, the activity line a ``tick`` carries, and the
counts this table names. The voice is a short label, then one plain sentence.

Internal names must never leave the API: ``StageKey`` is the pinned contract
vocabulary (spec § SSE); labels and blurbs are presentation and may change.

This module is a leaf: it imports only the contract vocabulary, so the
runtime, the stage loops and the model-call wrapper may all import it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from policy_atlas.api.contract import STAGE_KEYS, StageKey

#: ``(label, blurb)`` per public stage. Stages that share a card row (see
#: :data:`STAGE_ROW`) share the label: the row is what the user sees.
STAGE_PRESENTATION: dict[StageKey, tuple[str, str]] = {
    "acquire": ("Searching", "Querying the databases and collecting candidates."),
    "screen": ("Screening", "Reading each abstract against the question."),
    "classify": ("Classifying", "Labelling each source by its evidence type."),
    "appraise": ("Classifying", "Scoring how much weight each source can bear."),
    "ingest": (
        "Collecting the full texts",
        "Fetching each full text and making it searchable.",
    ),
    "characterise": ("Mapping", "What the evidence covers, and where it is thin."),
    "select": ("Shortlisting", "The strongest, most varied set for close reading."),
    "extract": ("Extracting findings", "Each finding is pulled out with its exact quote."),
    "group": ("Grouping findings", "Findings that answer the same question, together."),
    "synthesise": ("Writing", "A cited report, checked claim by claim."),
    "inherit": ("Reading the linked search", "Its documents and report join this task."),
    "suggest": ("Suggesting options", "From your plan, the baseline and any linked report."),
    "option_searches": ("Searching for each option", "One search per option."),
    "extract_interventions": ("Reading the abstracts", "Which interventions each source covers."),
    "longlist": (
        "Clustering into options",
        "Sources grouped into options. Options may be combined or added.",
    ),
    "longlist_status": (
        "Checking what is in place",
        "Each option against the measures already in place.",
    ),
    "option_profile": (
        "Estimating what each option would take",
        "Cost, time, workforce and who decides, for each option.",
    ),
    "constrain": ("Applying your constraints", "Each option checked against the plan's limits."),
    "theme": ("Grouping into themes", "Included options grouped into themes."),
    # Its own key, so the Evidence search's "select" blurb (a
    # ranking claim) never describes the shortlist proposal.
    "shortlist": ("Shortlisting", "Proposing options for close reading."),
    # The baseline chain.
    "baseline_search_plan": (
        "Planning the searches",
        "Searches for each department, nation and tier of government.",
    ),
    "first_read": ("Reading the documents", "Notes on every document that passed the screen."),
    "measures_ledger": (
        "Listing the measures",
        "What governments have done, decided or announced, with dates.",
    ),
    "baseline_analysts": (
        "Analysing",
        "The problem, its causes, what is in place and what is contested.",
    ),
    "baseline_write": ("Writing the baseline", "Each sentence checked against its source."),
    # The theory of change. A fan-out of
    # item searches has its own key and its step's label, so the two read as
    # one row.
    "toc_draft": ("Drafting the theory", "Boxes, connections and pathways from the plan."),
    "toc_read": ("Reading your diagram", "Boxes, connections and pathways from your diagram."),
    "toc_item_searches": ("Searching for each connection", "One search per connection."),
    "toc_select": ("Screening", "Reading each abstract against its connection."),
    "toc_discover": (
        "Looking for other routes",
        "Routes in the evidence the theory does not show.",
    ),
    "toc_merge": (
        "Merging similar steps",
        "Boxes and pathways that say the same thing, folded together.",
    ),
    "toc_search_new": (
        "Searching for the new connections",
        "One search per connection that discovery added.",
    ),
    "toc_new_link_searches": (
        "Searching for the new connections",
        "One search per connection that discovery added.",
    ),
    "toc_judge": ("Judging the evidence", "Each document against its connection."),
    "toc_search_again": (
        "Searching again for thin connections",
        "A second search, in the words of the research.",
    ),
    "toc_retry_searches": (
        "Searching again for thin connections",
        "A second search, in the words of the research.",
    ),
    "toc_figures": ("Finding the size of change", "The figures each document reports."),
    "toc_choose": ("Choosing pathways", "The best-evidenced routes kept."),
    "toc_summarise": (
        "Writing titles and summaries",
        "Plain titles and one sentence per connection.",
    ),
    # One call writes the whole report in this pass: no claim check, no
    # section-by-section writing (decision 4).
    "toc_report": ("Writing the report", "The report, as it is written."),
    # An assessment run: the option walks (one row for the fan-out and its
    # count), then each option's own steps, then the report.
    "option_assessments": (
        "Assessing each option",
        "One close reading for each option, a few at a time.",
    ),
    "assess_options": (
        "Assessing each option",
        "One close reading for each option, a few at a time.",
    ),
    "scoping_report": ("Writing the report", "The assessed options compared."),
    "option_search_plan": (
        "Planning the searches",
        "Searches for the option's effects, schemes, setting, delivery, critics and relatives.",
    ),
    "option_screen": ("Screening", "Reading each abstract against the option."),
    "scheme_ledger": (
        "Listing the schemes",
        "Each place and period where the option or a relative was tried.",
    ),
    "option_map": ("Mapping the evidence", "What the option's documents cover."),
    "option_analysts": (
        "Analysing",
        "Six questions about the option, each answered from the documents.",
    ),
    "option_claims": (
        "Weighing each step",
        "Each step of how the option would work, against the evidence.",
    ),
    "page_write": ("Writing the page", "Each sentence checked against its source."),
    "option_preferences": (
        "Checking your preferences",
        "The option against each preference in the plan.",
    ),
}

#: The card row each stage belongs to (direction C). Stages with the same
#: row key render as one row: classify and appraise as "Classifying". Search
#: and screen are two rows, "Searching" and "Screening". The client groups
#: by this key and decides nothing about rows itself.
STAGE_ROW: dict[StageKey, str] = {
    "acquire": "search",
    "screen": "screen",
    "classify": "categorise",
    "appraise": "categorise",
    "ingest": "ingest",
    "characterise": "characterise",
    "select": "select",
    "extract": "extract",
    "group": "group",
    "synthesise": "synthesise",
    "inherit": "inherit",
    "suggest": "suggest",
    "option_searches": "option_searches",
    "extract_interventions": "extract_interventions",
    "longlist": "longlist",
    "longlist_status": "longlist_status",
    "option_profile": "option_profile",
    "constrain": "constrain",
    "theme": "theme",
    "shortlist": "shortlist",
    "baseline_search_plan": "baseline_search_plan",
    "first_read": "first_read",
    "measures_ledger": "measures_ledger",
    "baseline_analysts": "baseline_analysts",
    "baseline_write": "baseline_write",
    "toc_draft": "toc_draft",
    "toc_read": "toc_read",
    "toc_item_searches": "toc_item_searches",
    "toc_select": "toc_select",
    "toc_discover": "toc_discover",
    "toc_merge": "toc_merge",
    # A fan-out shares its step's row.
    "toc_search_new": "toc_search_new",
    "toc_new_link_searches": "toc_search_new",
    "toc_judge": "toc_judge",
    "toc_search_again": "toc_search_again",
    "toc_retry_searches": "toc_search_again",
    "toc_figures": "toc_figures",
    "toc_choose": "toc_choose",
    "toc_summarise": "toc_summarise",
    "toc_report": "toc_report",
    "option_assessments": "assess_options",
    "assess_options": "assess_options",
    "scoping_report": "scoping_report",
    "option_search_plan": "option_search_plan",
    "option_screen": "option_screen",
    "scheme_ledger": "scheme_ledger",
    "option_map": "option_map",
    "option_analysts": "option_analysts",
    "option_claims": "option_claims",
    "page_write": "page_write",
    "option_preferences": "option_preferences",
}

#: The ``stage.completed.summary`` keys a done row shows, in order, each with
#: its noun: ``312 found · 118 relevant``. Chosen per stage, not an allow-list
#: ; the loops guarantee each named key is a top-level integer.
STAGE_COUNTS: dict[StageKey, tuple[tuple[str, str], ...]] = {
    "acquire": (("acquired", "found"),),
    "screen": (("relevant", "relevant"),),
    "classify": (("classified", "classified"),),
    "appraise": (),
    "ingest": (("ingested", "collected"),),
    "characterise": (("theme_count", "themes"),),
    "select": (("selected_count", "selected"),),
    "extract": (("finding_count", "findings"),),
    "group": (("group_count", "groups"),),
    "synthesise": (("section_count", "sections"),),
    "inherit": (("documents", "documents"),),
    "suggest": (("suggested", "suggested"),),
    "option_searches": (("total", "searches"), ("sources", "sources")),
    "extract_interventions": (("documents", "abstracts"),),
    "longlist": (("options", "options"),),
    "longlist_status": (("marked", "marked"),),
    "option_profile": (("profiled", "profiled"),),
    "constrain": (("excluded", "excluded"),),
    "theme": (("themes", "themes"),),
    "shortlist": (("shortlisted", "shortlisted"),),
    "baseline_search_plan": (("queries", "searches"),),
    # ``read`` on the row is :func:`displayed_counts`: this step's reads plus
    # the ones stored while the full texts were collected (``already_read``).
    "first_read": (("read", "read"),),
    "measures_ledger": (("measures", "measures"),),
    "baseline_analysts": (("papers", "papers"),),
    "baseline_write": (("section_count", "sections"),),
    # The counts the theory-of-change trace once worked out in
    # the browser ("test them", "kept") are summary keys of their own.
    "toc_draft": (("boxes", "boxes"), ("links", "connections"), ("pathways", "pathways")),
    "toc_read": (("boxes", "boxes"), ("links", "connections"), ("pathways", "pathways")),
    "toc_item_searches": (("total", "searches"), ("sources", "found")),
    "toc_select": (("screened", "read"), ("relevant", "relevant")),
    "toc_discover": (("accepted", "routes found"),),
    "toc_merge": (("merged", "merged"),),
    "toc_search_new": (("links", "connections"),),
    "toc_new_link_searches": (("total", "searches"), ("sources", "found")),
    "toc_judge": (("judgements", "judged"), ("test_them", "test them")),
    "toc_search_again": (("links", "connections"), ("judgements", "judged")),
    "toc_retry_searches": (("total", "searches"), ("sources", "found")),
    "toc_figures": (("figures", "figures"),),
    "toc_choose": (("kept", "kept"), ("set_aside", "set aside")),
    "toc_summarise": (),
    "toc_report": (),
    "option_assessments": (("total", "options"),),
    "assess_options": (("assessed", "assessed"), ("failed", "failed")),
    "scoping_report": (("written", "written"),),
    "option_search_plan": (("queries", "searches"),),
    "option_screen": (("relevant", "relevant"),),
    "scheme_ledger": (("schemes", "schemes"),),
    "option_map": (("themes", "themes"),),
    "option_analysts": (("papers", "papers"),),
    "option_claims": (("claims", "claims"),),
    "page_write": (("section_count", "sections"),),
    "option_preferences": (("checked", "checked"),),
}

#: The plain verb shown while a model call of this route step is in flight and
#: the stage's loop has published no line of its own. Keyed by the step
#: ids in ``model_routes.toml [steps]``; a test pins the coverage. Steps that
#: run outside a harness (chat, the agents) publish nothing; their verb is
#: here so the table is complete.
STEP_VERBS: dict[str, str] = {
    "classify_document": "Classifying",
    "screen_abstract": "Screening abstracts",
    "screen_full": "Reading full texts for relevance",
    "select_rerank": "Ranking sources",
    "characterise_discover": "Finding themes",
    "characterise_assign": "Assigning themes",
    "group_discover": "Finding groups",
    "group_assign": "Assigning findings to groups",
    "extract_iof_findings": "Extracting findings",
    "extract_icf_findings": "Extracting findings",
    "extract_interventions": "Reading abstracts for interventions",
    "extract_vet_iof_findings": "Checking findings",
    "extract_vet_icf_findings": "Checking findings",
    "extract_annotate_relevance": "Marking relevance",
    "search_generate_queries": "Writing search queries",
    "search_reformulate": "Rewriting search queries",
    "search_suggest": "Suggesting search queries",
    "search_queries_v2_openalex": "Writing search queries",
    "search_queries_v2_overton": "Writing search queries",
    "search_reformulate_v2_openalex": "Rewriting search queries",
    "search_reformulate_v2_overton": "Rewriting search queries",
    "synthesise_propose_sections": "Planning the sections",
    "synthesise_write_block_summary": "Summarising a section",
    "synthesise_write_artefact_summary": "Summarising the report",
    "synthesise_judge_summary": "Checking a summary",
    "synthesise_section_turn": "Writing",
    "synthesise_section_emit": "Writing",
    "synthesise_write_key_findings": "Writing the key findings",
    "synthesise_write_case_studies": "Writing the case studies",
    "synthesise_write_source_note": "Writing a source note",
    "synthesise_write_intro": "Writing the introduction",
    "judge_grounding": "Checking claims",
    "chat": "Answering",
    "task_title": "Naming the task",
    "chat_title": "Naming the chat",
    "agent_route": "Reading your reply",
    "agent_triage": "Deciding the next step",
    "agent_decide": "Deciding the next step",
    "agent_gate_sort": "Reading your answer",
    "agent_longlist_sort": "Reading your answer",
    "agent_option_design": "Designing the option",
    "agent_suggest": "Suggesting options",
    "task_agent_turn": "Drafting the plan",
    "task_agent_scoping_turn": "Drafting the plan",
    "longlist_discover": "Finding the options",
    "longlist_assign": "Assigning sources to options",
    "longlist_themes": "Finding themes",
    "longlist_assign_themes": "Assigning options to themes",
    "longlist_type": "Typing each option",
    "longlist_constrain": "Checking constraints",
    "longlist_distinct": "Checking the options are distinct",
    "longlist_authority": "Checking who can act",
    "longlist_shortlist": "Choosing the shortlist",
    "longlist_status": "Checking what is in place",
    "shortlist_note": "Updating the shortlist note",
    "option_profile_line": "Estimating each option",
    "option_profile_potential_impact": "Judging potential impact",
    "option_profile_ambition": "Judging ambition",
    "option_profile_setting": "Judging the setting",
    "option_profile_fold": "Folding duplicate options",
    "option_profile_place_sentences": "Describing the places",
    "first_read": "Reading the documents",
    "baseline_search_plan": "Planning the searches",
    "measures_ledger_part": "Listing the measures",
    "measures_ledger_merge": "Merging the list of measures",
    "baseline_analyst": "Writing a working paper",
    "baseline_write": "Writing the baseline",
    "baseline_write_repair": "Correcting sentences that failed a check",
    "option_search_plan": "Planning the searches",
    "option_screen": "Screening the documents",
    "scheme_ledger": "Listing the schemes",
    "option_map": "Mapping the evidence",
    "option_analyst": "Writing a working paper",
    "option_chain_repair": "Correcting the chain",
    "option_placement": "Weighing the documents on each step",
    "page_write": "Writing the page",
    "page_write_repair": "Correcting sentences that failed a check",
    "page_write_summary_repair": "Correcting section summaries that failed a check",
    "option_preferences": "Checking the preferences",
    "scoping_report": "Writing the report",
    "scoping_report_repair": "Correcting sentences that failed a check",
    "scoping_report_summary_repair": "Correcting section summaries that failed a check",
    "baseline_write_summary_repair": "Correcting section summaries that failed a check",
    # The theory of change: the trace's own words where it has them
    # (``TocTrace.tsx``), else one plain line per call.
    "task_agent_toc": "Drafting the plan",
    "toc_draft": "Drafting the theory",
    "toc_merge": "Merging steps that say the same thing",
    "toc_choose": "Choosing the pathways to keep",
    "toc_discover": "Looking for other routes in the evidence",
    "toc_judge": "Judging the evidence",
    "toc_figures": "Taking figures from the abstracts",
    "toc_pick": "Picking documents",
    "toc_summarise": "Writing the titles and the summary",
    "toc_report": "Writing the report",
    "toc_review": "Reviewing the theory",
    "toc_sense_check": "Checking the plan",
    "toc_import": "Reading your diagram",
    "toc_verdict": "Weighing the whole theory",
    "labs_agent": "Answering your message",
    "labs_claims": "Finding the claims",
    "labs_claim_check": "Checking the claims",
    "labs_expert_summary": "Summarising the researchers",
    "labs_vfm_draft": "Drafting the cost-benefit model",
}

#: Activity-line templates. The loops format these with their
#: own counts and publish the result as the tick's ``activity``; the client
#: renders the string as it is. Field names are the ``str.format`` keys.
ACTIVITY: dict[str, str] = {
    # acquire and screen stage 1: no honest total, so a running count
    "search.writing_queries": "Writing search queries",
    "acquire.searching": "searching · {found:,} found",
    "acquire.searching_again": "Search {pass_number} · {found:,} found",
    # The topic or semantic query out last, cut on a word
    "acquire.searching_query": "searching · {found:,} found · {query}",
    "acquire.searching_again_query": "Search {pass_number} · {found:,} found · {query}",
    # The passes that look works up by id
    "acquire.following": "following citations · {found:,} found",
    # While the ranked pool is kept, counted against
    # the search's candidates, so the count never reads as a drop
    "acquire.keeping": "keeping {kept:,} of {found:,} candidates",
    "screen.abstracts": "screening {remaining:,} abstracts · {relevant:,} relevant",
    # How a citations or lookup pass is named in the search's query
    # list (``search.query``), never by its ids
    "search.citations_from": "Following citations from {count:,} sources",
    "search.citations_from_one": "Following citations from 1 source",
    "search.lookup_works": "Looking up {count:,} cited works",
    "search.lookup_works_one": "Looking up 1 cited work",
    "search.lookup_documents": "Looking up {count:,} cited documents",
    "search.lookup_documents_one": "Looking up 1 cited document",
    # The same passes once the search has ended, as the saved
    # coverage names them
    "search.citations_followed": "Followed citations from {count:,} sources",
    "search.citations_followed_one": "Followed citations from 1 source",
    "search.works_looked_up": "Looked up {count:,} cited works",
    "search.works_looked_up_one": "Looked up 1 cited work",
    "search.documents_looked_up": "Looked up {count:,} cited documents",
    "search.documents_looked_up_one": "Looked up 1 cited document",
    # loops with a known total: "n of M <unit>"
    "screen.full_texts": "reading {done} of {total} full texts for relevance",
    "classify.progress": "{done:,} of {total:,} classified",
    # the stage fetches and indexes; it does not read
    "ingest.progress": "collecting {done} of {total}",
    "extract.progress": "{done} of {total} read for findings",
    "extract_interventions.progress": "{done:,} of {total:,} abstracts read",
    "first_read.progress": "{done:,} of {total:,} documents read",
    # batch stages: "batch n of M"
    "select.batches": "Ranking sources · batch {done} of {total}",
    "characterise.batches": "Assigning themes · batch {done} of {total}",
    "group.batches": "Assigning findings · batch {done} of {total}",
    "longlist.clustering": "options may be combined or added",
    "longlist.batches": "Assigning sources to options · batch {done} of {total}",
    "theme.batches": "Assigning options to themes · batch {done} of {total}",
    "constrain.batches": "Checking constraints · batch {done} of {total}",
    "option_profile.typing": "Typing options · batch {done} of {total}",
    "option_profile.places": "Describing the places · {done} of {total} options",
    # the option-search count, from the fan-out to the join
    "option_searches.progress": "{done} of {total} searches done · {sources:,} sources",
    # the writer: the section line rides on ``tick.section``
    "synthesise.section": "Section {number} of {total} · {title}",
    "synthesise.looking_for": "Looking for: {query}",
    "synthesise.reading_findings": "Reading findings",
    "synthesise.looking_up": "Looking up sources",
    "synthesise.writing": "Writing",
    "synthesise.checking": "Checking claims",
    "synthesise.revising": "Revising {count} claim",
    "synthesise.revising_many": "Revising {count} claims",
    "synthesise.key_findings": "Writing the key findings",
    "synthesise.sources": "Listing the sources",
    "synthesise.case_studies": "Writing the case studies",
    "synthesise.source_note": "Writing a source note",
    # The note's source, by its short name ("Smith 2023")
    "synthesise.source_note_named": "Writing a source note · {name}",
    "synthesise.intro": "Writing the introduction",
    "synthesise.summaries": "Summarising the sections",
    # The summaries pass, section by section, and its checks
    "synthesise.summary_section": "Summarising the sections · {done} of {total}",
    "synthesise.summary_check": "Checking the summaries",
    # The theory of change's loops. The
    # three fan-outs of item searches share one line.
    "toc_searches.progress": "{done} of {total} searches done · {found:,} found",
    "toc_select.progress": "{done:,} of {total:,} read · {relevant:,} relevant",
    "toc_judge.progress": "{done:,} of {total:,} documents",
    # An assessment run's option walks, from the fan-out to the wait's end
    "option_assessments.progress": "{done} of {total} options done",
}


def activity(key: str, **fields: Any) -> str:
    """Return the formatted activity line for ``key``.

    Args:
        key: A :data:`ACTIVITY` key.
        **fields: The template's fields.

    Returns:
        The line the client shows, in the plain voice.
    """
    return ACTIVITY[key].format(**fields)


STAGE_BY_REGISTRY: dict[str, StageKey] = {
    "acquire": "acquire",
    "screen": "screen",
    "screen_full": "screen",
    "classify": "classify",
    "appraise": "appraise",
    "ingest_full_text": "ingest",
    "characterise": "characterise",
    "select": "select",
    "extract": "extract",
    "group": "group",
    "synthesise": "synthesise",
    "inherit": "inherit",
    "suggest": "suggest",
    "option_searches": "option_searches",
    "extract_interventions": "extract_interventions",
    "longlist": "longlist",
    "longlist_status": "longlist_status",
    "option_profile": "option_profile",
    "constrain": "constrain",
    "theme": "theme",
    "shortlist": "shortlist",
    "baseline_search_plan": "baseline_search_plan",
    "first_read": "first_read",
    "measures_ledger": "measures_ledger",
    "baseline_analysts": "baseline_analysts",
    "baseline_write": "baseline_write",
    # Every theory-of-change step and fan-out by its own name. The
    # upload's read (``toc_read``) is the ``toc_draft`` component: the runner
    # stamps it on the payload (:func:`stage_for_payload`).
    "toc_draft": "toc_draft",
    "toc_item_searches": "toc_item_searches",
    "toc_select": "toc_select",
    "toc_discover": "toc_discover",
    "toc_merge": "toc_merge",
    "toc_search_new": "toc_search_new",
    "toc_new_link_searches": "toc_new_link_searches",
    "toc_judge": "toc_judge",
    "toc_search_again": "toc_search_again",
    "toc_retry_searches": "toc_retry_searches",
    "toc_figures": "toc_figures",
    "toc_choose": "toc_choose",
    "toc_summarise": "toc_summarise",
    "toc_report": "toc_report",
    "option_assessments": "option_assessments",
    "assess_options": "assess_options",
    "scoping_report": "scoping_report",
    "option_search_plan": "option_search_plan",
    "option_screen": "option_screen",
    "scheme_ledger": "scheme_ledger",
    "option_map": "option_map",
    "option_analysts": "option_analysts",
    "option_claims": "option_claims",
    "page_write": "page_write",
    "option_preferences": "option_preferences",
}


def stage_for_payload(payload: dict[str, Any]) -> StageKey | None:
    """Map a composed or registry component name onto a public stage key.

    The full-text screen (composed component ``screen_full``) emits no live
    stage frame: its progress shows as a line on the "Screening" row (task
    058, N2; its own row since owner round 8). The guard tests the composed ``component``,
    because the full-text screen's ``run.started`` payload carries
    ``registry_component = "screen"`` (testing that would show a duplicate
    Screening row).

    A payload the runner stamped with a public ``stage`` reports under it
    first: an uploaded theory's read is the ``toc_draft`` component, reported
    as ``toc_read``.
    """
    stamped = payload.get("stage")
    if isinstance(stamped, str) and stamped in STAGE_KEYS:
        return stamped
    from policy_atlas.runtime.steering import BASELINE_CONFIRM
    from policy_atlas.runtime.task_plan import canonical_steer_point, registry_component_for

    # The baseline gate's card is about the baseline, so its stage word is
    # stated here rather than inherited from the component name.
    if canonical_steer_point(payload.get("steer_point")) == BASELINE_CONFIRM:
        return "baseline_write"
    component = payload.get("component")
    if not isinstance(component, str):
        return None
    if component == "screen_full":
        return None
    registry_component = payload.get("registry_component")
    if not isinstance(registry_component, str):
        registry_component = registry_component_for(component)
    if registry_component == "screen_full":
        return None
    return STAGE_BY_REGISTRY.get(registry_component)


def _count_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value)


def displayed_counts(stage: StageKey, summary: Mapping[str, Any]) -> list[tuple[int, str]]:
    """The counts a finished stage shows, in table order.

    ``first_read`` stores ``read`` (what this step read) and ``already_read``
    (read while the full texts were collected). The row shows their sum, so
    documents read during collection still count as read.

    Args:
        stage: A public stage key.
        summary: The stage's summary. Nested values are ignored.

    Returns:
        ``(value, noun)`` pairs. A count the summary does not carry is left
        out. Zero is shown when the figures are present and add to zero.
    """
    shown: list[tuple[int, str]] = []
    for key, noun in STAGE_COUNTS.get(stage, ()):
        if stage == "first_read" and key == "read":
            fresh = _count_int(summary.get("read"))
            earlier = _count_int(summary.get("already_read"))
            if fresh is None and earlier is None:
                continue
            shown.append(((fresh or 0) + (earlier or 0), noun))
            continue
        value = _count_int(summary.get(key))
        if value is not None:
            shown.append((value, noun))
    return shown


def presentation(stage: StageKey) -> tuple[str, str]:
    """Return the server-owned label and blurb for a public stage."""
    return STAGE_PRESENTATION[stage]
