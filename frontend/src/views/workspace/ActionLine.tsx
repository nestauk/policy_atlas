import type { ReactNode } from "react";

import { scrub } from "../../lib/scrub";
import { BRAND_MARK_SIZE } from "../../ui/brand/foldMark";
import { FoldMarkAnimated } from "../../ui/brand/FoldMarkAnimated";
import { cn } from "../../ui/brand/cn";
import { useArrives } from "../../ui/motion/arrivals";

/** The grey action line under an agent's reply while it works:
 *  what it is doing, with the Policy Atlas fold mark
 *  turning (the mark, not the yellow dot, shows the agent
 *  is working). The Task Agent and the chats share it.
 *  After a dropped connection the mark holds still while the transcript is
 *  re-read. With no words yet the mark stands alone; a screen reader hears
 *  `quietLabel`. A step the agent has finished is the same line, still and
 *  not a live region (`status` false); a run of such steps shows the mark
 *  once, on its first line (`mark` false on the rest keeps the words aligned).
 *
 *  Args:
 *    label: What the agent is doing, in the server's words, or null.
 *    live: True while the work is arriving (the mark turns).
 *    arrivalId: The line's arrival id (it rises when it arrives).
 *    quietLabel: What a screen reader hears when there are no words.
 *    status: False for a finished step, which is no live region.
 *    mark: False leaves the mark's place empty. */
export function ActionLine({
  label,
  live,
  arrivalId,
  quietLabel = "Working",
  status = true,
  mark = true,
}: {
  label: ReactNode;
  live: boolean;
  arrivalId: string;
  quietLabel?: string;
  status?: boolean;
  mark?: boolean;
}) {
  const arrives = useArrives(arrivalId);
  return (
    <p role={status ? "status" : undefined} className={cn("mr-8 flex items-center gap-2 text-body text-grey", arrives && "anim-rise")}>
      <span className="inline-flex size-[17px] shrink-0 items-center justify-center" aria-hidden="true">
        {mark && <FoldMarkAnimated size={BRAND_MARK_SIZE} onDark={false} reducedMotion={live ? undefined : true} />}
      </span>
      {label === null ? <span className="sr-only">{quietLabel}</span> : typeof label === "string" ? scrub(label) : <span className="min-w-0">{label}</span>}
    </p>
  );
}
