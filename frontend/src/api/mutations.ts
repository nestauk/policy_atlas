import { useMutation, useMutationState, useQueryClient } from "@tanstack/react-query";
import { askForFinishAlerts } from "../lib/askForAlerts";
import { base64Of } from "../lib/base64";

import { useTaskFrames, watchFrames } from "./frameBus";
import type { components } from "./gen/types";
import { queryKeys, useApiClient } from "./queries";
import type { SseFrame } from "./sseFrame";

type CheckInResponseBody =
  | components["schemas"]["OptionResponse"]
  | components["schemas"]["FreeTextResponse"]
  | components["schemas"]["FreeTextConfirmResponse"]
  | components["schemas"]["AbortResponse"];

/** Throw the response's error envelope so callers can map `error.code`. */
function raise(error: unknown, status?: number): never {
  const body = error as { error?: { code?: string; message?: string } } | undefined;
  const code = body?.error?.code ?? "internal";
  const message = body?.error?.message ?? "Something went wrong";
  throw Object.assign(new Error(message), { code, status });
}

/**
 * Start a task from a question.
 *
 * ONE create call: the kind of work, the project and the
 * tasks it starts from all travel in the body and are written in one
 * transaction, so a create either lands whole or not at all. The separate
 * PATCH this used to make could fail after the task existed, leaving a real
 * but unassigned task — and "Starts from" cannot be built on a flow with
 * that failure mode.
 *
 * The opening task_agent turn is not posted here: the New Task
 * screen navigates to the Agent tab at once, and the tab streams the opening
 * turn with the words the person typed, so the planner's reply arrives where
 * they are looking instead of behind a blocked submit button.
 *
 * The task's name is derived from the question here. The task_agent's own
 * `plan.title` is deliberately not written back — that would be new
 * behaviour — so a task shows its derived name until renamed.
 */
export function useCreateTask() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (input: {
      question: string;
      projectId?: string | null;
      capability?: components["schemas"]["TaskCreate"]["capability"];
      fromTaskIds?: string[];
    }) => {
      const question = input.question.trim();
      const { data: task, error, response } = await client.POST("/api/v1/tasks", {
        body: {
          name: taskNameFromQuestion(question),
          question,
          capability: input.capability ?? "evidence_search",
          project_ids: input.projectId != null ? [input.projectId] : [],
          from_task_ids: input.fromTaskIds ?? [],
        },
      });
      if (task === undefined) raise(error, response.status);
      return task;
    },
    // "projects" is invalidated too, symmetric with `useUpdateTask`/
    // `useArchiveTask` below: a successful `projectId` assignment above
    // changes that project's derived `task_count`, a cross-family effect
    // the project list would otherwise keep showing stale until an
    // unrelated refetch.
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      // `/me` carries the task quota: the banner must appear
      // when this create was the last one allowed, not on the next page load.
      queryClient.invalidateQueries({ queryKey: queryKeys.me() });
    },
    // The feature was switched off since `/me` was read: read it again so the
    // New page shows the row as "Coming soon" without a reload.
    onError: (error) => {
      if ((error as { code?: string }).code === "capability_not_enabled") {
        queryClient.invalidateQueries({ queryKey: queryKeys.me() });
      }
    },
  });
}

/** A short display name from the question: no trailing question
 *  mark, and clipped on a word boundary rather than mid-word. */
export function taskNameFromQuestion(question: string, max = 80): string {
  const cleaned = question.trim().replace(/\s+/g, " ").replace(/\?+$/, "").trim();
  if (cleaned.length <= max) return cleaned;
  const clipped = cleaned.slice(0, max);
  const lastSpace = clipped.lastIndexOf(" ");
  return `${(lastSpace > max / 2 ? clipped.slice(0, lastSpace) : clipped).trimEnd()}…`;
}

/** `POST /api/v1/projects` — create a task (the screen word). */
export function useCreateProject() {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: { name: string; description?: string | null }) => {
      const { data, error, response } = await client.POST("/api/v1/projects", { body });
      if (data === undefined) raise(error, response.status);
      return data;
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["projects"] }),
  });
}

/** `PATCH .../{id}` — partial update (rename and/or question edit). */
export function useUpdateTask(taskId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    // `visibility`: owner-only, and refused 422 combined
    // with `project_ids` in one body — see `TaskUpdate`'s own docstring.
    mutationFn: async (body: components["schemas"]["TaskUpdate"]) => {
      const { data, error, response } = await client.PATCH("/api/v1/tasks/{task_id}", {
        params: { path: { task_id: taskId } },
        body,
      });
      if (data === undefined) raise(error, response.status);
      return data;
    },
    // The bare "tasks" root covers BOTH this task's detail key and the
    // tasks-list key (["tasks", "list", …]) — a rename must refresh the
    // landing card, not just the workspace header (F.2 finding).
    // "projects" is invalidated too: `visibility` and
    // `project_ids` are both patchable here, and either can change a
    // project's derived `task_count` or member visibility — a cross-family
    // effect from a task-family mutation, the same class of bug the
    // project-PATCH cascade below has to cover in the other direction.
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

/** `POST .../archive` — idempotent soft-delete (409 `run_active` while running). */
export function useArchiveTask(taskId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { data, error, response } = await client.POST(
        "/api/v1/tasks/{task_id}/archive",
        { params: { path: { task_id: taskId } } },
      );
      if (data === undefined) raise(error, response.status);
      return data;
    },
    // Same cross-family reasoning as `useUpdateTask`: archiving removes
    // the task from its project's active `task_count`.
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

/** `POST /api/v1/projects/{id}/archive`: the
 *  owner archives a project. It leaves the default Projects list and is
 *  listed under `status: "archived"`. In the same call the server archives
 *  each of the caller's own active tasks in it that is in no other active
 *  project and has no run under way; any other task is left as it is.
 *  Archiving an archived project changes nothing. */
export function useArchiveProject(projectId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { data, error, response } = await client.POST(
        "/api/v1/projects/{project_id}/archive",
        { params: { path: { project_id: projectId } } },
      );
      if (data === undefined) raise(error, response.status);
      return data;
    },
    // The archived tasks leave the task lists, so they refetch too.
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });
}

/**
 * `PATCH /api/v1/projects/{id}` — rename, re-describe, or (supplying
 * `visibility`) run the server's visibility cascade onto every member
 * task in one transaction. A cascade rewrites rows in the *task* family from a
 * *project* mutation, so both families are invalidated by prefix (not the
 * exact filtered key) so every `scope` variant currently cached is covered,
 * or a card would keep showing the pre-cascade visibility until an
 * unrelated refetch.
 */
export function useUpdateProject(projectId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: components["schemas"]["ProjectUpdate"]) => {
      const { data, error, response } = await client.PATCH("/api/v1/projects/{project_id}", {
        params: { path: { project_id: projectId } },
        body,
      });
      if (data === undefined) raise(error, response.status);
      return data;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });
}

type Frame<T extends SseFrame["type"]> = Extract<SseFrame, { type: T }>;
type AgentTurnFrame = Frame<"agent_turn.delta" | "agent_turn.completed" | "agent_turn.failed">;

/** Throw a failure frame's code, with the server's message when it sent one. */
function raiseFailed(frame: { code: string; message: string | null }): never {
  raise({ error: { code: frame.code, message: frame.message ?? undefined } });
}

/** `POST .../task-agent-turns` — one real task_agent turn. The route answers
 *  202 at once; the reply arrives on the task's stream as `agent_turn.delta`
 *  (the step's label first, with no text; then the whole text so far), then
 *  one `agent_turn.completed` (the stored turn) or `agent_turn.failed`.
 *  `clientTurnId` is minted by the caller per logical turn (one per
 *  submitted message, not per send attempt) so that retrying the same
 *  submission reuses the id rather than minting a fresh one the server
 *  would treat as a new turn. A refusal before admission (a fence, a
 *  turn already running) throws the server's envelope; a failed turn throws
 *  its code; no word of the turn for `STREAM_RESULT_GIVE_UP_MS` throws `lost`. */
export function useTaskAgentTurn(taskId: string) {
  const client = useApiClient();
  const frames = useTaskFrames();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (input: {
      message: string;
      clientTurnId: string;
      onText?: (text: string) => void;
      onLabel?: (label: string) => void;
    }): Promise<components["schemas"]["TaskAgentTurnOut"]> => {
      const watch = watchFrames(frames);
      try {
        const { data, error, response } = await client.POST("/api/v1/tasks/{task_id}/task-agent-turns", {
          params: { path: { task_id: taskId } },
          body: { message: input.message, client_turn_id: input.clientTurnId },
        });
        if (data === undefined) raise(error, response.status);
        const ours = (frame: SseFrame): frame is AgentTurnFrame =>
          (frame.type === "agent_turn.delta" || frame.type === "agent_turn.completed" || frame.type === "agent_turn.failed") &&
          frame.client_turn_id === input.clientTurnId;
        for (;;) {
          const frame = await watch.next(ours);
          if (frame === null) raise({ error: { code: "lost" } });
          if (frame.type === "agent_turn.completed") return frame.turn;
          if (frame.type === "agent_turn.failed") raiseFailed(frame);
          if (frame.label !== null) input.onLabel?.(frame.label);
          input.onText?.(frame.text);
        }
      } finally {
        watch.stop();
      }
    },
    // The stored turn replaces the streamed one: re-read before resolving.
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.taskRoot(taskId) }),
  });
}

/** `PATCH .../plan` — persist typed document edits onto the approved plan.
 *  A patch that adds or rewords options answers 202: the options' designs
 *  are written after the answer, and the edit is done when the new plan
 *  arrives on the stream (`plan.updated`) or fails (`plan.patch_failed`). */
export function usePatchPlan(taskId: string) {
  const client = useApiClient();
  const frames = useTaskFrames();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: components["schemas"]["PlanPatchIn"]): Promise<void> => {
      const watch = watchFrames(frames);
      try {
        const { data, error, response } = await client.PATCH("/api/v1/tasks/{task_id}/plan", {
          params: { path: { task_id: taskId } },
          body,
        });
        if (data === undefined) raise(error, response.status);
        if (!("job_id" in data)) return;
        const { job_id } = data;
        const outcome = await watch.next(
          (frame): frame is Frame<"plan.updated" | "plan.patch_failed"> =>
            (frame.type === "plan.updated" || frame.type === "plan.patch_failed") && frame.job_id === job_id,
        );
        if (outcome === null) raise({ error: { code: "lost" } });
        if (outcome.type === "plan.patch_failed") raiseFailed(outcome);
      } finally {
        watch.stop();
      }
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.taskRoot(taskId) }),
  });
}

/** `POST .../runs` — dispatch the approved plan's walk (409 while one is active). */
export function useStartRun(taskId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { data, error, response } = await client.POST("/api/v1/tasks/{task_id}/runs", {
        params: { path: { task_id: taskId } },
        body: {},
      });
      if (data === undefined) raise(error, response.status);
      return data;
    },
    // Every start is a click: the moment the browser lets the page ask to alert when it finishes.
    onMutate: askForFinishAlerts,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.taskRoot(taskId) }),
  });
}

/** The cancels asked in this tab, by task: the run strip and the trace both read them. */
const cancelRunKey = (taskId: string) => ["cancelRun", taskId] as const;

/** `POST .../runs/{run_id}/cancel` — stop a run. A waiting or paused run
 *  ends at once; a running run answers still `running` and ends as `aborted`
 *  at its step end. Kept for the tab's life, so the run's views can say a
 *  stop was asked (the run's read does not say so). */
export function useCancelRun(taskId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationKey: cancelRunKey(taskId),
    gcTime: Infinity,
    mutationFn: async (runId: string) => {
      const { data, error, response } = await client.POST("/api/v1/tasks/{task_id}/runs/{run_id}/cancel", {
        params: { path: { task_id: taskId, run_id: runId } },
      });
      if (data === undefined) raise(error, response.status);
      return data;
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.taskRoot(taskId) }),
  });
}

/**
 * The runs of a task this tab asked to stop, each with the status the
 * cancel answered: `running` means the run finishes its step first.
 *
 * Args:
 *   taskId: The task.
 *
 * Returns:
 *   The status each cancelled run had when the cancel answered, by run id.
 */
export function useStopsAsked(taskId: string): ReadonlyMap<string, string> {
  const answered = useMutationState({
    filters: { mutationKey: cancelRunKey(taskId), status: "success" },
    select: (mutation) => [mutation.state.variables as string, (mutation.state.data as { status: string }).status] as const,
  });
  return new Map(answered);
}

/** `POST .../plan/confirm-baseline` — record that a plan version was
 *  confirmed against its baseline: a plan-scoped record, not a
 *  steering decision, so it works whether or not a walk is active for it to
 *  hang on. Idempotent on the same `(artefact_id, plan_version)` pair. */
export function useConfirmBaseline(taskId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: components["schemas"]["ConfirmBaselineIn"]) => {
      const { data, error, response } = await client.POST(
        "/api/v1/tasks/{task_id}/plan/confirm-baseline",
        {
          params: { path: { task_id: taskId } },
          body,
        },
      );
      if (data === undefined) raise(error, response.status);
      return data;
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.taskRoot(taskId) }),
  });
}

// --- Baseline measures --------------------------------------

/** One correction of the baseline's measures: add one, change one, or remove one. */
export type MeasureWrite =
  | { kind: "add"; body: components["schemas"]["MeasureIn"] }
  | { kind: "change"; measureId: string; body: components["schemas"]["MeasurePatch"] }
  | { kind: "remove"; measureId: string };

/** `POST`, `PATCH` or `DELETE` on `.../baseline/measures`: the reader's
 *  correction while the baseline check-in is open. The baseline read is asked
 *  again after a write and after a refusal (a 409 `check_in_not_open` means
 *  the list is read-only now, so its controls go). */
export function useMeasureWrite(taskId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (write: MeasureWrite) => {
      if (write.kind === "add") {
        const { data, error, response } = await client.POST("/api/v1/tasks/{task_id}/baseline/measures", {
          params: { path: { task_id: taskId } },
          body: write.body,
        });
        if (data === undefined) raise(error, response.status);
        return;
      }
      const path = { task_id: taskId, measure_id: write.measureId };
      if (write.kind === "change") {
        const { data, error, response } = await client.PATCH("/api/v1/tasks/{task_id}/baseline/measures/{measure_id}", {
          params: { path },
          body: write.body,
        });
        if (data === undefined) raise(error, response.status);
        return;
      }
      const { error, response } = await client.DELETE("/api/v1/tasks/{task_id}/baseline/measures/{measure_id}", {
        params: { path },
      });
      if (!response.ok) raise(error, response.status);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: [...queryKeys.taskRoot(taskId), "baseline"] }),
  });
}

// --- Longlist --------------------------------------

/** Invalidate the longlist, every option card and the task itself (an add
 *  writes the header counts and can change `TaskOut.active_run`). */
function invalidateLonglist(queryClient: ReturnType<typeof useQueryClient>, taskId: string) {
  queryClient.invalidateQueries({ queryKey: [...queryKeys.taskRoot(taskId), "longlist"] });
  queryClient.invalidateQueries({ queryKey: [...queryKeys.taskRoot(taskId), "options"] });
  queryClient.invalidateQueries({ queryKey: queryKeys.task(taskId) });
}

/** `POST .../assessments` — assess the shortlisted options not yet assessed
 *  at their current design: one run, the options a few at a time, then the
 *  report. A 409 names why it could not start. */
/** Rewrite the report from the stored assessments, with no new search. */
export function useRewriteReport(taskId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { data, error, response } = await client.POST("/api/v1/tasks/{task_id}/report/rewrite", {
        params: { path: { task_id: taskId } },
      });
      if (data === undefined) raise(error, response.status);
      return data;
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.taskRoot(taskId) }),
  });
}

export function useStartAssessments(taskId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { data, error, response } = await client.POST("/api/v1/tasks/{task_id}/assessments", {
        params: { path: { task_id: taskId } },
      });
      if (data === undefined) raise(error, response.status);
      return data;
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.taskRoot(taskId) }),
  });
}

/** `POST .../options` — add an option by hand (the button's path, same
 *  handler as the chat verb *add*): mints it *added by you* and opens its
 *  option search. The route answers 202 with the job; the option is designed
 *  after it, and the add is done when `option.designed` arrives on the
 *  stream (then the card is read) or fails (`option.design_failed`). The
 *  search it opens arrives as the usual run frames. No word of the job for
 *  `STREAM_RESULT_GIVE_UP_MS` throws `lost`. */
export function useAddOption(taskId: string) {
  const client = useApiClient();
  const frames = useTaskFrames();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: components["schemas"]["OptionAddIn"]) => {
      const watch = watchFrames(frames);
      try {
        const { data, error, response } = await client.POST("/api/v1/tasks/{task_id}/options", {
          params: { path: { task_id: taskId } },
          body,
        });
        if (data === undefined) raise(error, response.status);
        const { job_id } = data;
        const outcome = await watch.next(
          (frame): frame is Frame<"option.designed" | "option.design_failed"> =>
            (frame.type === "option.designed" || frame.type === "option.design_failed") && frame.job_id === job_id,
        );
        if (outcome === null) raise({ error: { code: "lost" } });
        if (outcome.type === "option.design_failed") raiseFailed(outcome);
        const card = await client.GET("/api/v1/tasks/{task_id}/options/{option_id}", {
          params: { path: { task_id: taskId, option_id: outcome.option_id } },
        });
        if (card.data === undefined) raise(card.error, card.response.status);
        queryClient.setQueryData([...queryKeys.taskRoot(taskId), "options", outcome.option_id], card.data);
        return card.data;
      } finally {
        watch.stop();
      }
    },
    onSuccess: () => invalidateLonglist(queryClient, taskId),
  });
}

/** `POST .../options/{option_id}/exclude` (with the user's optional reason)
 *  or `.../include` (a rebuild's constrain will not exclude it again). Both
 *  return the option's card, written straight into its query. */
export function useOptionVerb(taskId: string, verb: "exclude" | "include") {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (input: { optionId: string; reason?: string }) => {
      const { data, error, response } = await client.POST(
        `/api/v1/tasks/{task_id}/options/{option_id}/${verb}`,
        {
          params: { path: { task_id: taskId, option_id: input.optionId } },
          body: input.reason !== undefined ? { reason: input.reason } : null,
        },
      );
      if (data === undefined) raise(error, response.status);
      return data;
    },
    onSuccess: (data, input) => {
      queryClient.setQueryData([...queryKeys.taskRoot(taskId), "options", input.optionId], data);
      queryClient.invalidateQueries({ queryKey: [...queryKeys.taskRoot(taskId), "longlist"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.task(taskId) });
    },
  });
}

/** `POST .../options/{option_id}/shortlist` or `.../unshortlist` (no body):
 *  puts an option on the shortlist as added by you, or takes it off (a
 *  Policy Atlas pick becomes set aside). Returns the option's card, written
 *  straight into its query, like exclude and include. */
export function useShortlistVerb(taskId: string, verb: "shortlist" | "unshortlist") {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (input: { optionId: string }) => {
      const { data, error, response } = await client.POST(`/api/v1/tasks/{task_id}/options/{option_id}/${verb}`, {
        params: { path: { task_id: taskId, option_id: input.optionId } },
      });
      if (data === undefined) raise(error, response.status);
      return data;
    },
    onSuccess: (data, input) => {
      queryClient.setQueryData([...queryKeys.taskRoot(taskId), "options", input.optionId], data);
      invalidateLonglist(queryClient, taskId);
    },
  });
}

/** `POST .../shortlist/suggest` (no body, 202): opens a shortlist walk that
 *  fills the open places. Refused with 409 `run_active`, `capacity`,
 *  `plan_stale` or `nothing_to_propose`; the view words `plan_stale` with
 *  `suggestConflictSentences`. */
export function useSuggestMore(taskId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { data, error, response } = await client.POST("/api/v1/tasks/{task_id}/shortlist/suggest", {
        params: { path: { task_id: taskId } },
      });
      if (data === undefined) raise(error, response.status);
      return data;
    },
    onSuccess: () => {
      invalidateLonglist(queryClient, taskId);
      queryClient.invalidateQueries({ queryKey: queryKeys.taskRoot(taskId) });
    },
  });
}

/** `POST .../check-ins/{id}/response` — option/abort answers and the free-text
 *  compile→confirm ladder. A free-text answer is compiled after the route
 *  answers 202 with the job: the request waits for `checkin.compiled` (or
 *  `checkin.compile_failed`) on the stream, then reads the render and its
 *  confirm token from `GET .../compile/{job_id}`. With no frame in
 *  `STREAM_RESULT_GIVE_UP_MS` it reads the result anyway, and waits again
 *  while the server says the compile still runs (`compile_pending`). */
export function useAnswerCheckIn(taskId: string) {
  const client = useApiClient();
  const frames = useTaskFrames();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (input: { checkInId: string; body: CheckInResponseBody }) => {
      const watch = watchFrames(frames);
      try {
        const path = { task_id: taskId, check_in_id: input.checkInId };
        const { data, error, response } = await client.POST(
          "/api/v1/tasks/{task_id}/check-ins/{check_in_id}/response",
          { params: { path }, body: input.body },
        );
        if (!response.ok) raise(error, response.status);
        if (response.status !== 202 || data === undefined) return { kind: "answered" as const };
        const { job_id } = data;
        for (;;) {
          const outcome = await watch.next(
            (frame): frame is Frame<"checkin.compiled" | "checkin.compile_failed"> =>
              (frame.type === "checkin.compiled" || frame.type === "checkin.compile_failed") && frame.job_id === job_id,
          );
          if (outcome?.type === "checkin.compile_failed") raiseFailed(outcome);
          const read = await client.GET("/api/v1/tasks/{task_id}/check-ins/{check_in_id}/compile/{job_id}", {
            params: { path: { ...path, job_id } },
          });
          if (read.data !== undefined) return { kind: "compiled" as const, compiled: read.data };
          const pending = (read.error as { error?: { code?: string } } | undefined)?.error?.code === "compile_pending";
          if (outcome !== null || !pending) raise(read.error, read.response.status);
        }
      } finally {
        watch.stop();
      }
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.taskRoot(taskId) }),
  });
}

type Schemas = components["schemas"];

/** One edit to a theory of change. */
export type TocEdit =
  | { kind: "createBox"; body: Schemas["TocBoxCreate"] }
  | { kind: "patchBox"; boxId: string; body: Schemas["TocBoxPatch"] }
  | { kind: "deleteBox"; boxId: string; revision: number }
  | { kind: "moveBox"; boxId: string; body: Schemas["TocMoveIn"] }
  | { kind: "resetLayout" }
  | { kind: "createLink"; body: Schemas["TocLinkCreate"] }
  | { kind: "patchLink"; linkId: string; body: Schemas["TocLinkPatch"] }
  | { kind: "deleteLink"; linkId: string; revision: number }
  | { kind: "undo"; eventId: string }
  | { kind: "check"; body: Schemas["TocCheckIn"] }
  | { kind: "evidence"; evidenceId: string; body: Schemas["TocEvidencePatch"] }
  | { kind: "keep"; body: Schemas["TocLinksIn"] }
  | { kind: "addStudy"; linkId: string; body: Schemas["TocStudyIn"] }
  | { kind: "decide"; linkId: string; accept: boolean }
  | { kind: "stop" }
  | { kind: "checkFull" }
  | { kind: "review" }
  | { kind: "proposal"; proposalId: string; body: Schemas["TocProposalDecideIn"] }
  | { kind: "dismiss"; proposalId: string }
  | { kind: "updateReport"; proposalId?: string };

/** The opening words of the message an upload sends: its bubble shows the file. */
export const UPLOAD_MESSAGE = "I've uploaded my own theory of change";

/** The message an upload sends to start the planner: the file's name, then the user's note. */
export function uploadMessage(name: string, note: string): string {
  return `${UPLOAD_MESSAGE} (${name}).${note === "" ? "" : `\n\n${note}`}`;
}

/** Marks an upload in progress, so the chat finds it again after a tab switch. */
export const tocUploadKey = (taskId: string) => ["toc-upload", taskId] as const;

/**
 * `POST .../toc/uploads` — the user's own theory diagram:
 * stored, then read by the model (about half a minute).
 * Upload the user's diagram, then send the message that starts the planner.
 * Both happen in one job, so they finish even if the chat closes meanwhile
 * (the user switches tab while the diagram is read). The route answers 202;
 * the read arrives on the stream as `toc.upload_read` (or
 * `toc.upload_failed`), and no word of it for `STREAM_RESULT_GIVE_UP_MS`
 * throws `lost`.
 */
export function useTocUpload(taskId: string) {
  const client = useApiClient();
  const frames = useTaskFrames();
  const queryClient = useQueryClient();
  return useMutation({
    mutationKey: tocUploadKey(taskId),
    mutationFn: async ({ file, note }: { file: File; note: string }) => {
      const type = file.type === "image/jpg" ? "image/jpeg" : file.type;
      if (type !== "image/png" && type !== "image/jpeg" && type !== "application/pdf") {
        throw new Error("Upload a PNG, JPEG or PDF file.");
      }
      if (file.size > 10 * 1024 * 1024) throw new Error("The file must be under 10 MB.");
      const data_base64 = await base64Of(file);
      const watch = watchFrames(frames);
      let read: Frame<"toc.upload_read">;
      try {
        const { data, error, response } = await client.POST("/api/v1/tasks/{task_id}/toc/uploads", {
          params: { path: { task_id: taskId } },
          body: { file_name: file.name, content_type: type, data_base64, message: uploadMessage(file.name, note) },
        });
        if (data === undefined) raise(error, response.status);
        const { job_id } = data;
        const outcome = await watch.next(
          (frame): frame is Frame<"toc.upload_read" | "toc.upload_failed"> =>
            (frame.type === "toc.upload_read" || frame.type === "toc.upload_failed") && frame.job_id === job_id,
        );
        if (outcome === null) raise({ error: { code: "lost" } });
        if (outcome.type === "toc.upload_failed") raiseFailed(outcome);
        read = outcome;
      } finally {
        watch.stop();
      }
      // After the draft, the upload itself answers in the chat (its suggestions); before, the planner reads it.
      if (read.answered) return read;
      const turn = await client.POST("/api/v1/tasks/{task_id}/task-agent-turns", {
        params: { path: { task_id: taskId } },
        body: { message: uploadMessage(file.name, note), client_turn_id: crypto.randomUUID() },
      });
      if (turn.data === undefined) raise(turn.error, turn.response.status);
      return read;
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.taskRoot(taskId) }),
  });
}

/** The upload running for a task, if any: its file and note, whichever chat started it. */
export function useTocUploading(taskId: string): { file: File; note: string } | null {
  const running = useMutationState({
    filters: { mutationKey: tocUploadKey(taskId), status: "pending" },
    select: (mutation) => mutation.state.variables as { file: File; note: string },
  });
  return running.at(-1) ?? null;
}

/**
 * Every theory-of-change write, as one mutation. Each refreshes the graph,
 * its evidence and History (all under the task's `toc` key). A 409
 * `toc_stale_revision` reaches the caller as `error.code`.
 */
export function useTocEdit(taskId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (edit: TocEdit) => {
      const task = { task_id: taskId };
      const done = ({ data, error, response }: { data?: unknown; error?: unknown; response: Response }) => {
        if (!response.ok) raise(error, response.status);
        return data;
      };
      switch (edit.kind) {
        case "createBox":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/boxes", { params: { path: task }, body: edit.body }));
        case "patchBox":
          return done(await client.PATCH("/api/v1/tasks/{task_id}/toc/boxes/{box_id}", { params: { path: { ...task, box_id: edit.boxId } }, body: edit.body }));
        case "deleteBox":
          return done(
            await client.DELETE("/api/v1/tasks/{task_id}/toc/boxes/{box_id}", { params: { path: { ...task, box_id: edit.boxId }, query: { expected_revision: edit.revision } } }),
          );
        case "moveBox":
          return done(await client.PATCH("/api/v1/tasks/{task_id}/toc/boxes/{box_id}/position", { params: { path: { ...task, box_id: edit.boxId } }, body: edit.body }));
        case "resetLayout":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/layout/reset", { params: { path: task } }));
        case "createLink":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/links", { params: { path: task }, body: edit.body }));
        case "patchLink":
          return done(await client.PATCH("/api/v1/tasks/{task_id}/toc/links/{link_id}", { params: { path: { ...task, link_id: edit.linkId } }, body: edit.body }));
        case "deleteLink":
          return done(
            await client.DELETE("/api/v1/tasks/{task_id}/toc/links/{link_id}", { params: { path: { ...task, link_id: edit.linkId }, query: { expected_revision: edit.revision } } }),
          );
        case "undo":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/events/{event_id}/undo", { params: { path: { ...task, event_id: edit.eventId } } }));
        case "check":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/check", { params: { path: task }, body: edit.body }));
        case "evidence":
          return done(await client.PATCH("/api/v1/tasks/{task_id}/toc/evidence/{evidence_id}", { params: { path: { ...task, evidence_id: edit.evidenceId } }, body: edit.body }));
        case "keep":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/links/keep", { params: { path: task }, body: edit.body }));
        case "decide":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/links/{link_id}/decide", { params: { path: { ...task, link_id: edit.linkId } }, body: { accept: edit.accept } }));
        case "review":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/review", { params: { path: task } }));
        case "proposal":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/proposals/{proposal_id}/decide", { params: { path: { ...task, proposal_id: edit.proposalId } }, body: edit.body }));
        case "dismiss":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/proposals/{proposal_id}/dismiss", { params: { path: { ...task, proposal_id: edit.proposalId } } }));
        case "updateReport":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/report/update", { params: { path: task, query: edit.proposalId !== undefined ? { proposal_id: edit.proposalId } : {} } }));
        case "stop":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/check/stop", { params: { path: task } }));
        case "checkFull":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/check/full", { params: { path: task } }));
        case "addStudy":
          return done(await client.POST("/api/v1/tasks/{task_id}/toc/links/{link_id}/studies", { params: { path: { ...task, link_id: edit.linkId } }, body: edit.body }));
      }
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.toc(taskId) }),
  });
}
