import { useEffect, useRef } from "react";
import { useNavigate } from "react-router";

import { useApiClient, useTasks } from "../api/queries";
import { hasResult } from "../ui/brand/taskStatus";
import { activeRun } from "./scopingActivity";
import type { CheckStatus } from "./toc/types";

/**
 * Browser alerts when a task's work finishes: a theory
 * drafted, an evidence check finished, an evidence search ready, or a walk
 * waiting for an answer. They show while any Policy Atlas tab is open, when
 * that task is not the page in view. Uses the browser's own notifications;
 * nothing is sent from the server.
 */

const TOC_ALERT: Partial<Record<CheckStatus, string>> = {
  drafted: "Your theory of change is drafted. Review it, then check the evidence.",
  checked: "The evidence check is finished.",
  stopped: "The evidence check was stopped.",
  failed: "The evidence check failed.",
};

/** What a theory-of-change alert says, by the theory's state; null while the walks go on. */
export function tocAlertText(status: CheckStatus | undefined): string | null {
  return status === undefined ? null : (TOC_ALERT[status] ?? null);
}

/** Watch the walks of the user's own tasks and alert when one finishes or waits for the user. Mount once, in the app shell. */
export function useFinishAlerts(): void {
  // Own tasks only: the default list also holds the organisation's tasks (every task, for an administrator).
  const tasks = useTasks({ scope: "mine" }, { background: true });
  const client = useApiClient();
  const navigate = useNavigate();
  // The last status seen per task: a running or paused walk's, or null when none runs.
  const seen = useRef(new Map<string, string | null>());

  useEffect(() => {
    const list = tasks.data?.data;
    if (list === undefined) return;
    for (const task of list) {
      const now = activeRun(task)?.status ?? null;
      const before = seen.current.get(task.task_id);
      // The user stream marks a run ended before the list is read again (it
      // asks for that read at once): wait for the read, which says why the
      // run ended.
      if (now === null && before != null && task.latest_run?.ended_at === null) continue;
      seen.current.set(task.task_id, now);
      // The first sighting only records; an alert needs a change seen in this session.
      if (before === undefined || before === now || before === null) continue;
      const inView = document.visibilityState === "visible" && window.location.pathname.startsWith(`/tasks/${task.task_id}`);
      if (inView || typeof Notification === "undefined" || Notification.permission !== "granted") continue;
      // A question opens the Agent tab, where it is asked; anything else opens the Result.
      const show = (body: string, path = `/tasks/${task.task_id}/result`) => {
        const alert = new Notification(task.name, { body, tag: `pa-${task.task_id}` });
        alert.onclick = () => {
          window.focus();
          void navigate(path);
          alert.close();
        };
      };
      if (now === "paused") {
        show("Policy Atlas has a question for you.", `/tasks/${task.task_id}`);
        continue;
      }
      if (now !== null) continue;
      // The person stopped it: they know, so no alert.
      if (task.latest_run?.end_reason === "cancelled") continue;
      if (task.capability === "theory_of_change") {
        void client
          .GET("/api/v1/tasks/{task_id}/toc", { params: { path: { task_id: task.task_id } } })
          .then(({ data }) => {
            const text = tocAlertText(data?.check_status);
            if (text !== null) show(text);
          });
        continue;
      }
      const status = task.latest_run?.status;
      show(hasResult(status) ? "Your results are ready." : "The run stopped before finishing.");
    }
  }, [tasks.data, client, navigate]);
}
