/**
 * The action row of one of the smaller outputs (in-app feedback): Copy and
 * the thumbs, with no Report button.
 *
 * One place holds what differs between the outputs: the feature flag, the
 * surface, the word for the output, and whether the row is the quiet form
 * (an output in running text) or always visible. The API has the same flag
 * and surface for each type of output (`RATING_RULES` in the feedback
 * router).
 */
import type { FeedbackBody } from "../../api/feedback";
import { feedbackEnabled, type FeedbackElement } from "../../lib/feedback";
import { usePublicView } from "../publicView";
import { OutputActions } from "./OutputActions";
import { RATING_REASONS } from "./questions";

// A claim has its own row (`ClaimFlag`), so it has no entry here.
type RatedType = Exclude<keyof typeof RATING_REASONS, "claim">;
/** The sections of a theory-of-change report that take a rating: the API's keys. */
export type TocSectionKey = NonNullable<Extract<FeedbackBody, { kind: "rating" }>["section_key"]>;

const ROWS = {
  chat_answer: { element: "rating_chat", surface: "chat_answer", noun: "answer", quiet: true },
  section: { element: "rating_section", surface: "report_section", noun: "section", quiet: true },
  // A section of a theory-of-change report: the flag and the surface of a report section.
  toc_section: { element: "rating_section", surface: "report_section", noun: "section", quiet: true },
  finding: { element: "rating_finding", surface: "findings_row", noun: "finding", quiet: false },
  toc_link: { element: "rating_toc_link", surface: "toc_link_panel", noun: "link", quiet: false },
  assessment: {
    element: "rating_assessment",
    surface: "scoping_assessment",
    noun: "assessment",
    quiet: false,
  },
  source: { element: "rating_source", surface: "source_dossier", noun: "source", quiet: false },
} as const satisfies Record<RatedType, { element: FeedbackElement; surface: string; noun: string; quiet: boolean }>;

/**
 * Whether one type of output has the row on this page: its flag is on, and
 * the page is not a public view.
 *
 * Args:
 *   type: The type of output.
 */
export function useOutputRating(type: RatedType): boolean {
  const publicView = usePublicView();
  return feedbackEnabled(ROWS[type].element) && !publicView;
}

/**
 * The row of one output. Nothing on a public view, with the flag off, or
 * for an output with no id.
 *
 * Args:
 *   taskId: The task.
 *   type: The type of output.
 *   id: The output's id, as the API takes it. Undefined: no row.
 *   storedId: The target id of a stored rating, when it is not `id` (a
 *     theory-of-change link: the link id and its evidence version).
 *   sectionKey: The section of a theory-of-change report. That output only.
 *   copyText: The text that Copy puts on the clipboard.
 *   className: Placement.
 */
export function OutputRating({
  taskId,
  type,
  id,
  storedId,
  sectionKey,
  copyText,
  className,
}: {
  taskId: string;
  type: RatedType;
  id: string | undefined;
  storedId?: string;
  sectionKey?: TocSectionKey;
  copyText: string;
  className?: string;
}) {
  const shown = useOutputRating(type);
  if (!shown || id === undefined) return null;
  const row = ROWS[type];
  return (
    <OutputActions
      taskId={taskId}
      target={{ type, id, storedId, sectionKey }}
      surface={row.surface}
      noun={row.noun}
      copyText={copyText}
      reasons={RATING_REASONS[type]}
      quiet={row.quiet}
      className={className}
    />
  );
}
