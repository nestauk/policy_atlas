import { useState } from "react";

import { useAuth } from "../auth";
import { CloseButton } from "../ui/brand/CloseButton";

export const SENSITIVE_INFO_BANNER_KEY = "policy-atlas.dismiss-sensitive-banner";

export const HOLIDAY_MESSAGE =
  "Happy holidays from the Policy Atlas team! We are away until January and will answer support requests when we return.";

const SENSITIVE_INFO_MESSAGE = "Do not enter sensitive or confidential information.";

/** The holiday message shows up to the end of 4 January 2027, by the clock of
 *  the person's own computer. From 5 January only the warning shows. */
const HOLIDAY_MESSAGE_ENDS = new Date(2027, 0, 5);

function readDismissed(): boolean {
  try {
    return sessionStorage.getItem(SENSITIVE_INFO_BANNER_KEY) === "1";
  } catch {
    return false;
  }
}

function persistDismissed(): void {
  try {
    sessionStorage.setItem(SENSITIVE_INFO_BANNER_KEY, "1");
  } catch {
    // sessionStorage can throw in private mode; still hide for this mount.
  }
}

/** Narrow Nesta-red warning under the global nav on authenticated pages. */
export function SensitiveInfoBanner() {
  const auth = useAuth();
  const [dismissed, setDismissed] = useState(readDismissed);

  if (auth.user === null || dismissed) return null;
  const showHoliday = new Date() < HOLIDAY_MESSAGE_ENDS;

  return (
    <div
      role="status"
      // A screen warning, not part of a printed report.
      className="print-hide flex shrink-0 items-center justify-between gap-3 bg-red px-5 py-1.5 text-body text-white"
    >
      {showHoliday ? (
        // Both messages share one grid cell and take turns (`anim-banner-swap`);
        // the warning runs half a cycle (5 s) behind. Both delays skip the
        // 0.4 s slide-in, so the banner opens with the holiday message in
        // place. Each message is as tall as the cell, so a slide by its own
        // height takes it fully out of the frame. Both stay in the page for
        // screen readers.
        <div className="grid min-w-0 overflow-hidden">
          <p className="anim-banner-swap flex items-center [animation-delay:-0.4s]">{HOLIDAY_MESSAGE}</p>
          <p className="anim-banner-swap flex items-center [animation-delay:-5.4s]">
            {SENSITIVE_INFO_MESSAGE}
          </p>
        </div>
      ) : (
        <p>{SENSITIVE_INFO_MESSAGE}</p>
      )}
      <CloseButton
        aria-label="Dismiss warning"
        tone="onRed"
        className="-my-1.5"
        onClick={() => {
          persistDismissed();
          setDismissed(true);
        }}
      />
    </div>
  );
}
