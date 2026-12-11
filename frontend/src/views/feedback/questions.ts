/**
 * The two questions about the use of an output (in-app feedback, element C),
 * for each capability: their words, their answers and their reasons.
 *
 * - The use-intent question, on a completed output: "Would you use this in
 *   your work?".
 * - The follow-up, three weeks later: "Did you use this in your work?".
 *
 * The dialog (`UseIntentPrompt`) takes a question from here. The API accepts a code only for
 * the capability that it belongs to, so each list here must match the list of
 * that capability in the API
 * (`backend/src/policy_atlas/api/contract/feedback.py`). A code that two
 * capabilities share has the same spelling in both.
 */
import type { FeedbackBody } from "../../api/feedback";
import type { FeedbackElement } from "../../lib/feedback";

export type UseIntentBody = Extract<FeedbackBody, { kind: "use_intent" }>;
export type UseOutcomeBody = Extract<FeedbackBody, { kind: "use_outcome" }>;
type ChangeReason = NonNullable<UseIntentBody["change_reasons"]>[number];
type Reasons = Readonly<Partial<Record<ChangeReason, string>>>;

/** The optional second step of an answer: chips to choose, and a note. */
export interface SecondStep {
  /** The heading of the chips. */
  prompt: string;
  /** The field of the request that takes the chosen chips. */
  field: "change_reasons" | "how_used" | "why_not";
  /** The chips, in display order: code to label. */
  chips: Readonly<Record<string, string>>;
}

export interface Question {
  /** The feedback kind. It is also the name of the field that takes the answer. */
  kind: "use_intent" | "use_outcome";
  /** Where the dialog asks the question. The API checks it against the task. */
  surface: UseIntentBody["surface"] | UseOutcomeBody["surface"];
  /** The question, as the title of the dialog. */
  title: string;
  /** The label of the corner button that opens the dialog again. */
  corner: string;
  /** The answers, in display order: code to label. "Not now" is not one of them. */
  answers: Readonly<Record<string, string>>;
  /** The second step of each answer that has one. Another answer gets a short confirmation. */
  steps: Readonly<Record<string, SecondStep>>;
}

/** The questions of one capability. */
export interface OutputQuestions {
  /** The feature flag of the use-intent question for this capability. */
  element: FeedbackElement;
  intent: Question;
  outcome: Question;
}

const INTENT_ANSWERS = {
  as_is: "Yes, as it is",
  with_edits: "Yes, with edits",
  no: "No",
} satisfies Record<Exclude<UseIntentBody["use_intent"], "dismissed">, string>;

const OUTCOME_ANSWERS = {
  as_is: "Yes, as it was",
  with_edits: "Yes, with edits",
  no: "No",
  not_yet: "Not yet",
} satisfies Record<Exclude<UseOutcomeBody["use_outcome"], "dismissed">, string>;

const HOW_USED: SecondStep = {
  prompt: "How did you use it?",
  field: "how_used",
  chips: {
    shared: "Shared with colleagues",
    informed_briefing: "Informed a briefing or submission",
    starting_point: "Starting point for further research",
    background: "Background understanding",
    other: "Other",
  } satisfies Record<NonNullable<UseOutcomeBody["how_used"]>[number], string>,
};

/** "Why not?" has these two beside the change reasons of the capability. */
const WHY_NOT_ONLY = {
  no_longer_needed: "No longer needed",
  used_another_source: "Used another source",
} satisfies Partial<Record<NonNullable<UseOutcomeBody["why_not"]>[number], string>>;

function intent(
  surface: UseIntentBody["surface"],
  title: string,
  corner: string,
  reasons: Readonly<Record<string, string>>,
): Question {
  const change: SecondStep = {
    prompt: "What would need to change?",
    field: "change_reasons",
    chips: reasons,
  };
  return {
    kind: "use_intent",
    surface,
    title,
    corner,
    answers: INTENT_ANSWERS,
    steps: { with_edits: change, no: change },
  };
}

function outcome(title: string, corner: string, reasons: Readonly<Record<string, string>>): Question {
  const whyNot: SecondStep = {
    prompt: "Why not?",
    field: "why_not",
    chips: { ...reasons, ...WHY_NOT_ONLY },
  };
  return {
    kind: "use_outcome",
    surface: "output_follow_up",
    title,
    corner,
    answers: OUTCOME_ANSWERS,
    steps: { as_is: HOW_USED, with_edits: HOW_USED, no: whyNot },
  };
}

const REPORT_REASONS = {
  missing_evidence: "Missing evidence",
  wrong_emphasis: "Wrong emphasis",
  accuracy_concern: "Accuracy concern",
  length: "Length",
  tone_or_format: "Tone or format",
  other: "Other",
} satisfies Reasons;

const TOC_REASONS = {
  missing_steps: "Missing steps or outcomes",
  implausible_links: "Links not plausible",
  missing_evidence: "Missing evidence",
  accuracy_concern: "Accuracy concern",
  other: "Other",
} satisfies Reasons;

const SCOPING_REASONS = {
  missing_options: "Missing options",
  wrong_assessment: "Assessment seems wrong",
  missing_evidence: "Missing evidence",
  wrong_emphasis: "Wrong emphasis",
  accuracy_concern: "Accuracy concern",
  length: "Length",
  tone_or_format: "Tone or format",
  other: "Other",
} satisfies Reasons;

/** On an Evidence search report. */
export const REPORT_INTENT = intent(
  "report_key_findings",
  "Would you use this report in your work?",
  "Would you use this report?",
  REPORT_REASONS,
);

/** On a theory of change. */
export const TOC_INTENT = intent(
  "toc_result",
  "Would you use this theory of change in your work?",
  "Would you use this theory of change?",
  TOC_REASONS,
);

/** On an Options scoping comparison report. */
export const SCOPING_INTENT = intent(
  "scoping_report",
  "Would you use this options report in your work?",
  "Would you use this report?",
  SCOPING_REASONS,
);

export const REPORT_QUESTIONS: OutputQuestions = {
  element: "use_intent",
  intent: REPORT_INTENT,
  outcome: outcome(
    "Did you use this report in your work?",
    "Did you use this report?",
    REPORT_REASONS,
  ),
};

export const TOC_QUESTIONS: OutputQuestions = {
  element: "use_intent_toc",
  intent: TOC_INTENT,
  outcome: outcome(
    "Did you use this theory of change in your work?",
    "Did you use this theory of change?",
    TOC_REASONS,
  ),
};

export const SCOPING_QUESTIONS: OutputQuestions = {
  element: "use_intent_scoping",
  intent: SCOPING_INTENT,
  outcome: outcome(
    "Did you use this options report in your work?",
    "Did you use this report?",
    SCOPING_REASONS,
  ),
};

/** The questions of each capability, by the capability's name in the API. */
export const QUESTIONS_OF: Readonly<Record<string, OutputQuestions | undefined>> = {
  evidence_search: REPORT_QUESTIONS,
  theory_of_change: TOC_QUESTIONS,
  options_scoping: SCOPING_QUESTIONS,
};

/**
 * Build the request for one answer.
 *
 * Args:
 *   question: The question that was answered.
 *   output: Where it was asked, and the output that it is about. `artefactId`
 *     is absent for a theory of change. `shownAt` is for the use-intent
 *     question only: the API stores the first show of a follow-up itself.
 *   answer: The code of the answer, or `dismissed` for "Not now".
 *   second: The chips and the note of the second step, when the user sent it.
 *
 * Returns:
 *   The body of `POST /api/v1/feedback`.
 */
export function answerBody(
  question: Question,
  output: { surface: Question["surface"]; taskId: string; artefactId?: string; shownAt?: string },
  answer: string,
  second?: { chips: string[]; note: string | null },
): FeedbackBody {
  const step = question.steps[answer];
  return {
    kind: question.kind,
    surface: output.surface,
    task_id: output.taskId,
    artefact_id: output.artefactId,
    ...(output.shownAt === undefined ? {} : { shown_at: output.shownAt }),
    [question.kind]: answer,
    ...(second === undefined || step === undefined
      ? {}
      : { [step.field]: second.chips, note: second.note }),
    // The codes are checked where each question is defined, above.
  } as FeedbackBody;
}

type RatingBody = Extract<FeedbackBody, { kind: "rating" }>;

/** The reasons of a report section, which two outputs share. */
const SECTION_REASONS = {
  not_supported: "Not supported by sources",
  missing_evidence: "Missing evidence",
  wrong_emphasis: "Wrong emphasis",
  other: "Other",
} as const;

/**
 * The reasons after a thumbs-down, for each type of output that has them.
 * The codes are the API's (`RATING_RULES` in the feedback router). A code that
 * two outputs share has the same label, so that reasons compare across
 * outputs.
 */
export const RATING_REASONS = {
  claim: {
    wrong_fact: "Wrong fact or number",
    overstated: "Overstated",
    not_supported: "Not supported by sources",
    misses_nuance: "Misses nuance",
  },
  chat_answer: {
    not_supported: "Not supported by sources",
    misses_question: "Doesn't answer the question",
    wrong_fact: "Wrong fact or number",
    other: "Other",
  },
  section: SECTION_REASONS,
  // A section of a theory-of-change report has the reasons of a report section.
  toc_section: SECTION_REASONS,
  finding: {
    wrong_direction: "Wrong direction of effect",
    wrong_number: "Wrong number",
    not_in_source: "Not what the source says",
    other: "Other",
  },
  toc_link: {
    verdict_too_strong: "Verdict too strong",
    verdict_too_weak: "Verdict too weak",
    summary_wrong: "Summary misreads the evidence",
    other: "Other",
  },
  assessment: {
    wrong_rating: "A rating seems wrong",
    not_supported: "Not supported by sources",
    missing_evidence: "Missing evidence",
    other: "Other",
  },
  source: {
    not_relevant: "Not relevant to the question",
    wrong_type: "Wrong evidence type",
    wrong_strength: "Wrong strength",
    other: "Other",
  },
} satisfies Partial<
  Record<RatingBody["target_type"], Partial<Record<NonNullable<RatingBody["reasons"]>[number], string>>>
>;
