import { useEffect } from "react";

import { awaitingStreamResult } from "../api/frameBus";
import { hasPlanEdits } from "../store/planEdits";

/**
 * A tab that stays open keeps the code it loaded. The API names its release
 * in an `X-Release` header on every answer; when it is newer than the
 * release this bundle was built as (`VITE_RELEASE`), the tab reloads at the
 * next moment that loses nothing: a route change, or the tab showing again,
 * and never while a field holds text not yet sent, a task holds plan edits
 * not yet applied, or a request still waits for its result on the stream. With either number
 * missing or 0, nothing happens.
 */

let newestSeen = 0;

function builtRelease(): number {
  return Number(import.meta.env.VITE_RELEASE ?? "0") || 0;
}

/** Record the release an API answer names. */
export function noteServerRelease(header: string | null): void {
  const release = Number(header);
  if (Number.isFinite(release) && release > newestSeen) newestSeen = release;
}

/** Whether a field on the page holds text: a reload would lose it. */
function holdsUnsentText(): boolean {
  const fields = document.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(
    'textarea, input:not([type]), input[type="text"], input[type="search"], input[type="email"], input[type="url"]',
  );
  return [...fields].some((field) => !field.disabled && !field.readOnly && field.value.trim() !== "");
}

/**
 * Reload when a newer release was seen and nothing would be lost.
 *
 * Args:
 *   reload: Injectable for tests.
 *
 * Returns:
 *   Whether the tab reloads.
 */
export function reloadIfNewerRelease(reload: () => void = () => window.location.reload()): boolean {
  const built = builtRelease();
  if (built === 0 || newestSeen <= built || holdsUnsentText() || hasPlanEdits() || awaitingStreamResult()) return false;
  reload();
  return true;
}

/** Reload for a newer release on each route change and when the tab shows. Mount once, in the shell. */
export function useReloadForNewRelease(pathname: string): void {
  useEffect(() => {
    reloadIfNewerRelease();
  }, [pathname]);
  useEffect(() => {
    const onVisibility = () => {
      if (document.visibilityState === "visible") reloadIfNewerRelease();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);
}

/** Test helper: forget the releases seen. */
export function resetSeenRelease(): void {
  newestSeen = 0;
}
