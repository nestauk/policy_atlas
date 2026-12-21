/**
 * In-app feedback: the feature flags.
 *
 * Each feedback element has its own flag, so that each one can ship alone.
 * `VITE_FEEDBACK` is a comma-separated list of the elements that are on. It is
 * read at build time. The API has the same list
 * in `POLICY_ATLAS_FEEDBACK` and returns a 404 for an element that is off.
 */

/** The feedback elements. The names are the same as in the API settings. */
export type FeedbackElement =
  | "citation_flag"
  | "missing_paper"
  | "use_intent"
  // The use-intent question on a theory of change, and on an options report.
  | "use_intent_toc"
  | "use_intent_scoping"
  // "Did you use this in your work?", three weeks after an output.
  | "use_follow_up"
  | "claim_flag"
  | "problem_report"
  | "onboarding"
  // The thumbs on the five smaller outputs. A claim's are behind `claim_flag`.
  | "rating_chat"
  | "rating_section"
  | "rating_finding"
  | "rating_toc_link"
  | "rating_assessment"
  // The thumbs on a source's pane.
  | "rating_source";

/**
 * Whether a feedback element is on in this build.
 *
 * Args:
 *   element: The element name.
 *
 * Returns:
 *   True when `VITE_FEEDBACK` names the element.
 */
export function feedbackEnabled(element: FeedbackElement): boolean {
  return (import.meta.env.VITE_FEEDBACK ?? "")
    .split(",")
    .map((name: string) => name.trim())
    .includes(element);
}
