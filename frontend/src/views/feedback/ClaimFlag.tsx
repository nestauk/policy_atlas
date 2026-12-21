/**
 * The feedback on a claim (in-app feedback, element D).
 *
 * - `ClaimActions` is the action row at the foot of the claim's evidence
 *   sheet: Copy and the two thumbs (`OutputActions`). A thumbs-down opens a
 *   panel with the reasons of a claim and an optional note.
 * - `ClaimHoverActions` is the same row, with no words, in the hover preview
 *   of a claim in the report body. Its thumbs-down is saved, and then opens
 *   the sheet at the panel. The buttons are a shortcut for a pointer. A
 *   keyboard and a screen reader get the row in the sheet.
 */
import { useEffect, useRef } from "react";

import { OutputActions } from "./OutputActions";
import { RATING_REASONS } from "./questions";

/**
 * The action row at the foot of the sheet: Copy and the two thumbs.
 *
 * Args:
 *   taskId: The task.
 *   artefactId: The report that holds the claim.
 *   claimId: The claim.
 *   copyText: The text that Copy puts on the clipboard.
 *   openAtPanel: Whether the sheet opened from a thumbs-down in the hover
 *     preview: open the panel and scroll to it.
 */
export function ClaimActions({
  taskId,
  artefactId,
  claimId,
  copyText,
  openAtPanel = false,
}: {
  taskId: string;
  artefactId: string;
  claimId: string;
  copyText: string;
  openAtPanel?: boolean;
}) {
  const box = useRef<HTMLElement>(null);
  useEffect(() => {
    const row = box.current;
    if (!openAtPanel || row === null) return undefined;
    const show = () => row.scrollIntoView({ block: "start" });
    show();
    if (typeof ResizeObserver === "undefined" || row.parentElement === null) return undefined;
    // The sheet moves after it opens: it puts the focus at its top, and each
    // source block above this row gets taller when its passage loads. So the
    // row is shown again after each change, until the reader acts.
    const observer = new ResizeObserver(show);
    observer.observe(row.parentElement);
    const stop = () => observer.disconnect();
    const acts = ["pointerdown", "wheel", "touchmove", "keydown"] as const;
    for (const act of acts) window.addEventListener(act, stop, { capture: true, once: true });
    return () => {
      stop();
      for (const act of acts) window.removeEventListener(act, stop, { capture: true });
    };
  }, [openAtPanel]);
  return (
    <section ref={box} aria-label="Feedback on this claim" className="border-t border-line pt-2">
      <OutputActions
        taskId={taskId}
        artefactId={artefactId}
        target={{ type: "claim", id: claimId }}
        surface="report_claim_sidebar"
        noun="claim"
        copyText={copyText}
        defaultPanelOpen={openAtPanel}
        reasons={RATING_REASONS.claim}
      />
    </section>
  );
}

/**
 * The action row in the hover preview of a claim in the report body: Copy and
 * the two thumbs, with no words.
 *
 * Args:
 *   taskId: The task.
 *   artefactId: The report that holds the claim.
 *   claimId: The claim.
 *   copyText: The text that Copy puts on the clipboard.
 *   onDown: Opens the claim's evidence sheet with the thumbs-down panel open.
 */
export function ClaimHoverActions({
  taskId,
  artefactId,
  claimId,
  copyText,
  onDown,
}: {
  taskId: string;
  artefactId: string;
  claimId: string;
  copyText: string;
  onDown: () => void;
}) {
  return (
    <OutputActions
      taskId={taskId}
      artefactId={artefactId}
      target={{ type: "claim", id: claimId }}
      // The API has one surface for a rating of a claim.
      surface="report_claim_sidebar"
      noun="claim"
      copyText={copyText}
      onDown={onDown}
      className="-mx-1 mt-1 border-t border-line pt-1"
    />
  );
}
