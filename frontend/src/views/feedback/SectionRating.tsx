/**
 * The action row at the foot of one report section (in-app feedback): Copy
 * and the thumbs, in the quiet form.
 *
 * The rating is about the section's first block. The server reads the other
 * blocks of the section and the hash of each one.
 */
import { feedbackEnabled } from "../../lib/feedback";
import { usePublicView } from "../publicView";
import { OutputActions } from "./OutputActions";
import { RATING_REASONS } from "./questions";

/**
 * The row of one section. Nothing on a public view or with the flag off.
 *
 * Args:
 *   taskId: The task.
 *   blockId: The first block of the section, or undefined for a section
 *     with no prose.
 *   copyText: The text that Copy puts on the clipboard.
 */
export function SectionRating({
  taskId,
  blockId,
  copyText,
}: {
  taskId: string;
  blockId: string | undefined;
  copyText: string;
}) {
  const publicView = usePublicView();
  if (!feedbackEnabled("rating_section") || publicView || blockId === undefined) return null;
  return (
    <OutputActions
      taskId={taskId}
      target={{ type: "section", id: blockId }}
      surface="report_section"
      noun="section"
      copyText={copyText}
      reasons={RATING_REASONS.section}
      quiet
      className="mt-2"
    />
  );
}
