/**
 * The use-intent question of each capability (in-app feedback, element C):
 * its words, its surface and its reasons.
 *
 * The dialog (`UseIntentPrompt`) takes one of these from the page that mounts
 * it. The API accepts a reason code only for the capability that it belongs
 * to, so each list here must match the list of that capability in the API
 * (`backend/src/policy_atlas/api/contract/feedback.py`). A code that two
 * capabilities share has the same spelling in both.
 */
import type { FeedbackBody } from "../../api/feedback";

export type UseIntentBody = Extract<FeedbackBody, { kind: "use_intent" }>;
export type ChangeReason = NonNullable<UseIntentBody["change_reasons"]>[number];

export interface IntentQuestion {
  /** Where the question is asked. The API checks it against the task. */
  surface: UseIntentBody["surface"];
  /** The question, as the title of the dialog. */
  title: string;
  /** The label of the corner button that opens the dialog again. */
  corner: string;
  /** "What would need to change?", in display order. */
  reasons: Readonly<Partial<Record<ChangeReason, string>>>;
}

/** On an Evidence search report. */
export const REPORT_INTENT: IntentQuestion = {
  surface: "report_key_findings",
  title: "Would you use this report in your work?",
  corner: "Would you use this report?",
  reasons: {
    missing_evidence: "Missing evidence",
    wrong_emphasis: "Wrong emphasis",
    accuracy_concern: "Accuracy concern",
    length: "Length",
    tone_or_format: "Tone or format",
    other: "Other",
  },
};

/** On a theory of change. */
export const TOC_INTENT: IntentQuestion = {
  surface: "toc_result",
  title: "Would you use this theory of change in your work?",
  corner: "Would you use this theory of change?",
  reasons: {
    missing_steps: "Missing steps or outcomes",
    implausible_links: "Links not plausible",
    missing_evidence: "Missing evidence",
    accuracy_concern: "Accuracy concern",
    other: "Other",
  },
};

/** On an Options scoping comparison report. */
export const SCOPING_INTENT: IntentQuestion = {
  surface: "scoping_report",
  title: "Would you use this options report in your work?",
  corner: "Would you use this report?",
  reasons: {
    missing_options: "Missing options",
    wrong_assessment: "Assessment seems wrong",
    missing_evidence: "Missing evidence",
    wrong_emphasis: "Wrong emphasis",
    accuracy_concern: "Accuracy concern",
    length: "Length",
    tone_or_format: "Tone or format",
    other: "Other",
  },
};
