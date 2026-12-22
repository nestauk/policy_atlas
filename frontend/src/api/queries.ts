import { useMemo } from "react";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";

import { useAuth } from "../auth";
import { apiError } from "../lib/errors";
import { useTaskStreamConnected, useUserStreamStatus, type UserStreamStatus } from "../store/streamPresence";
import { slowWhileFailing } from "./readPolicy";
import { createAuthedApiClient } from "./client";
import type { components } from "./gen/types";
import { isRunActive } from "../views/scopingActivity";

/**
 * Query-key roots, shared with `src/store/useRunStream.tsx` so SSE-driven
 * invalidation can target "everything under this task" without every
 * hook here needing to know about the stream.
 */
export const queryKeys = {
  me: () => ["me"] as const,
  taskRoot: (taskId: string) => ["tasks", taskId] as const,
  // `scope` and `project_id` are embedded via the whole `query` object, so
  // they participate in the key automatically — every
  // distinct filter combination, including the switcher's future `scope`,
  // gets its own cache entry rather than silently serving another scope's
  // rows.
  tasks: (query?: TasksQuery) => ["tasks", "list", query] as const,
  tasksPaged: (query?: Omit<TasksQuery, "page">) => ["tasks", "list", "paged", query] as const,
  projectsPaged: (query?: Omit<ProjectsQuery, "page">) => ["projects", "list", "paged", query] as const,
  task: (taskId: string) => ["tasks", taskId, "detail"] as const,
  checkIns: (taskId: string, status?: "pending" | "all") =>
    ["tasks", taskId, "check-ins", status] as const,
  funnel: (taskId: string) => ["tasks", taskId, "funnel"] as const,
  landscape: (taskId: string, scope?: "cited") =>
    ["tasks", taskId, "landscape", scope] as const,
  evidence: (taskId: string, query?: EvidenceQuery) =>
    ["tasks", taskId, "evidence", query?.page, query?.page_size, query?.status, query?.cited, query?.sort, query?.order, query?.theme, query?.origin, query?.evidence_type, query?.strength, query?.year_from, query?.year_to, query?.country, query?.query, query?.depth, query?.appraised] as const,
  findings: (taskId: string, query?: FindingsQuery) =>
    ["tasks", taskId, "findings", query?.page, query?.page_size, query?.profile, query?.facet, query?.group, query?.group_id, query?.source_id] as const,
  decisions: (taskId: string, page?: number, pageSize?: number) =>
    ["tasks", taskId, "decisions", page, pageSize] as const,
  taskAgentTurns: (taskId: string, page?: number, pageSize?: number) =>
    ["tasks", taskId, "task-agent-turns", page, pageSize] as const,
  plan: (taskId: string) => ["tasks", taskId, "plan"] as const,
  runs: (taskId: string, page?: number, pageSize?: number, parentless?: boolean) =>
    ["tasks", taskId, "runs", page, pageSize, parentless] as const,
  artefact: (taskId: string) => ["tasks", taskId, "artefact"] as const,
  sourceDossier: (taskId: string, sourceId: string) =>
    ["tasks", taskId, "source-dossier", sourceId] as const,
  sourceRecords: (taskId: string, sourceId: string, optionId?: string | null) =>
    ["tasks", taskId, "source-records", sourceId, optionId ?? null] as const,
  /** Prefix shared by every filtered variant below — invalidate with this,
   *  not the filtered key, so a mutation clears every consumer's cache
   *  regardless of which `kind`/`status` it queried with (partial match
   *  requires the invalidated key to be an actual prefix of the stored one). */
  conversationsRoot: (taskId: string) => ["tasks", taskId, "conversations"] as const,
  conversations: (taskId: string, query?: ConversationQuery) =>
    [...queryKeys.conversationsRoot(taskId), query?.kind, query?.status] as const,
  conversation: (conversationId: string) => ["conversations", conversationId, "detail"] as const,
  chatTurns: (conversationId: string) => ["conversations", conversationId, "turns"] as const,
  // Same whole-object embedding as `tasks` above, so `scope` differs the
  // key without a separate positional argument.
  projects: (query?: ProjectsQuery) => ["projects", "list", query] as const,
  project: (projectId: string) => ["projects", projectId, "detail"] as const,
  toc: (taskId: string) => ["tasks", taskId, "toc"] as const,
  tocEvidence: (taskId: string) => ["tasks", taskId, "toc", "evidence"] as const,
  tocHistory: (taskId: string) => ["tasks", taskId, "toc", "history"] as const,
  tocProposals: (taskId: string) => ["tasks", taskId, "toc", "proposals"] as const,
};

/** `GET /api/v1/tasks` filters. `scope` defaults server-side to `all`; the
 *  frontend passes it explicitly only where a caller needs something other
 *  than that default. */
interface TasksQuery {
  status?: "active" | "archived" | "all";
  scope?: "all" | "mine";
  project_id?: string | null;
  page?: number;
  page_size?: number;
}

/** `GET /api/v1/projects` filters (`status`: `active`, the server's default,
 *  hides archived projects; `archived` lists only those; `all` both). */
interface ProjectsQuery {
  scope?: "all" | "mine";
  status?: "active" | "archived" | "all";
  page?: number;
  page_size?: number;
}

/** Shared shape for the paginated read models (`evidence`, `findings`,
 *  `decisions`) — server page-size cap is 200, default 50 (web-api.md
 *  § Pagination). */
interface PageQuery {
  page?: number;
  page_size?: number;
}

type EvidenceStatusFilter =
  | "found"
  | "screened_out"
  | "relevant"
  | "not_selected"
  | "selected"
  | "read_in_full"
  | "findings_extracted"
  | "cited"
  | "unavailable"
  | "Included";

export interface EvidenceQuery extends PageQuery {
  status?: EvidenceStatusFilter[];
  cited?: boolean;
  /** Server-side sort key (default unsorted); `order` is 422 without it. */
  sort?: "title" | "year" | "type" | "strength" | "status" | "relevance";
  order?: "asc" | "desc";
  /** Theme id (`ThemeOut.theme_id`) — collection-true across pages. */
  theme?: string;
  origin?: "OpenAlex" | "Overton" | "Uploaded";
  evidence_type?: string;
  strength?: "Very strong" | "Strong" | "Moderate" | "Limited" | "Weak" | "Unrated";
  year_from?: number;
  year_to?: number;
  /** Publisher country as the Landscape chart's row shows it (any spelling:
   *  "United Kingdom", "GB" and "UK" name the same sources); "Not reported"
   *  keeps the sources with none. */
  country?: string;
  /** A coverage row's `query_id` (`CoverageQueryOut` / `CoveragePassOut`):
   *  only the sources that search or pass returned; an empty page for a
   *  search from before the ids were kept. */
  query?: number;
  /** The read depth the Status column shows. */
  depth?: "full_text" | "abstract" | "title";
  /** `true`: the documents the appraise stage scored, the funnel's
   *  quality-checked row. */
  appraised?: boolean;
}

interface FindingsQuery extends PageQuery {
  profile?: "iof" | "icf";
  facet?: string;
  group?: string;
  group_id?: string;
  source_id?: string;
}

/** Filters for the task conversation library. */
interface ConversationQuery {
  kind?: "task_agent" | "chat";
  status?: "active" | "closed" | "archived";
}

/** One authed `openapi-fetch` client per active `AuthApi` identity. */
export function useApiClient() {
  const auth = useAuth();
  return useMemo(() => createAuthedApiClient(auth), [auth]);
}

/**
 * `GET /api/v1/me` — the caller's own identity row, provisioned
 * on first call. Keys the whole tenancy UI: a `null` `organisation` hides
 * the scope switcher and every org-scoped affordance.
 *
 * `staleTime: Infinity` is deliberate: the identity fields change only via
 * an ops action (enrol/de-enrol, admin grant/revoke) — never something this
 * app writes — so paying for a refetch on every navigation would buy
 * nothing. An ops change reaches an open session at a fresh load, which
 * starts a fresh `QueryClient` and re-fetches for free, or when the API
 * refuses a task because its feature is off. The one in-session change is
 * `task_quota.used`. `useCreateTask` invalidates this query in both cases.
 */
export function useMe() {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.me(),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/me");
      if (error) throw apiError(error, response);
      return data;
    },
    staleTime: Infinity,
  });
}

/** `GET /api/v1/tasks` — paginated, owner-scoped. Live landing statuses:
 *  the user stream patches each run's status into the list as it moves.
 *  While that stream is not connected and a listed run is active, the list
 *  is read on a timer instead (every 15 s; every 60 s while the server
 *  refuses the stream), so a card never keeps showing "Running" after the
 *  run has moved on. */
/**
 * The page size a one-page list read asks for when its caller names none: the
 * server's cap. The Tasks and Projects lists page at 20 by default,
 * so a picker or a name lookup that reads one page would otherwise
 * stop at the first 20 rows without saying so.
 */
export const WHOLE_LIST_PAGE_SIZE = 200;

/** How often a task list is read while one of its runs is active and the user stream is not connected. */
const LIST_POLL_MS = 15_000;
/** The same while the server refuses the user stream (too many open). */
const LIST_POLL_BLOCKED_MS = 60_000;

/** A task list's timer: none while the user stream carries the runs' changes. */
function listPollMs(userStream: UserStreamStatus): number | false {
  if (userStream === "connected") return false;
  return userStream === "blocked" ? LIST_POLL_BLOCKED_MS : LIST_POLL_MS;
}

/** Whether a Labs task's work runs (`TaskOut.labs_status`). Its work is no
 *  run, so the user stream never carries it. */
const labsWorking = (task: { labs_status?: string | null }) => task.labs_status === "running";

/** A list holding Labs work is read on the timer even while the user stream is connected. */
function labsPollMs(pollMs: number | false): number {
  return pollMs === false ? LIST_POLL_MS : pollMs;
}

export function useTasks(query?: TasksQuery, options?: { enabled?: boolean; background?: boolean }) {
  const client = useApiClient();
  const pollMs = listPollMs(useUserStreamStatus());
  return useQuery({
    queryKey: queryKeys.tasks(query),
    enabled: options?.enabled,
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks", {
        params: { query: { page_size: WHOLE_LIST_PAGE_SIZE, ...query } },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    refetchInterval: (activeQuery) => {
      const rows = activeQuery.state.data?.data ?? [];
      if (rows.some(labsWorking)) return slowWhileFailing(labsPollMs(pollMs), activeQuery);
      // A scoping task can be busy while its `latest_run` is finished (an
      // option search runs under `active_run` only).
      const hasActiveRun = rows.some(isRunActive);
      return hasActiveRun && pollMs !== false ? slowWhileFailing(pollMs, activeQuery) : false;
    },
    // A hidden tab sends no timed request. While timers stand in for the
    // user stream, the finish alerts' list is read once when the tab shows
    // again, which brings back a finish missed while it was hidden.
    refetchOnWindowFocus: options?.background === true && pollMs !== false,
  });
}

/**
 * `GET /api/v1/tasks`, a page at a time, for a list with "Show more".
 * The server keeps 20 a page and says `has_more`;
 * the next page is asked for only when it does. `data.pages` holds the pages
 * in order.
 */
export function useTasksPaged(
  query?: Omit<TasksQuery, "page">,
  options?: { enabled?: boolean },
) {
  const client = useApiClient();
  const pollMs = listPollMs(useUserStreamStatus());
  return useInfiniteQuery({
    queryKey: queryKeys.tasksPaged(query),
    enabled: options?.enabled,
    initialPageParam: 1,
    queryFn: async ({ pageParam }) => {
      const { data, error, response } = await client.GET("/api/v1/tasks", {
        params: { query: { ...query, page: pageParam } },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    getNextPageParam: (last) =>
      last.pagination.has_more === true ? last.pagination.page + 1 : undefined,
    refetchInterval: (activeQuery) => {
      const rows = activeQuery.state.data?.pages.flatMap((page) => page.data) ?? [];
      if (rows.some(labsWorking)) return slowWhileFailing(labsPollMs(pollMs), activeQuery);
      const hasActiveRun = rows.some(isRunActive);
      return hasActiveRun && pollMs !== false ? slowWhileFailing(pollMs, activeQuery) : false;
    },
  });
}

/** `GET /api/v1/projects` — the screen's Projects, with a derived task count.
 *  One page of up to {@link WHOLE_LIST_PAGE_SIZE} unless the caller names a
 *  size: pickers and name lookups read every project. */
export function useProjects(query?: ProjectsQuery) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.projects(query),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/projects", {
        params: { query: { page_size: WHOLE_LIST_PAGE_SIZE, ...query } },
      });
      if (error) throw apiError(error, response);
      return data;
    },
  });
}

/**
 * `GET /api/v1/projects`, a page at a time, for the Projects list with "Show
 * more": 20 a page by default, the next page asked for
 * only while `has_more`. `data.pages` holds the pages in order, as
 * {@link useTasksPaged}.
 */
export function useProjectsPaged(query?: Omit<ProjectsQuery, "page">) {
  const client = useApiClient();
  return useInfiniteQuery({
    queryKey: queryKeys.projectsPaged(query),
    initialPageParam: 1,
    queryFn: async ({ pageParam }) => {
      const { data, error, response } = await client.GET("/api/v1/projects", {
        params: { query: { ...query, page: pageParam } },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    getNextPageParam: (last) =>
      last.pagination.has_more === true ? last.pagination.page + 1 : undefined,
  });
}

/** `GET /api/v1/projects/{project_id}`. */
export function useProject(projectId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.project(projectId),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/projects/{project_id}", {
        params: { path: { project_id: projectId } },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(projectId),
  });
}

/** `GET /api/v1/tasks/{task_id}`.
 *
 *  `options.pollWhileRunning` keeps `latest_run.status` fresh while a run is
 *  active and the task's stream, which says when it moves, is not connected. */
export function useTask(taskId: string, options?: { pollWhileRunning?: boolean }) {
  const client = useApiClient();
  const streamConnected = useTaskStreamConnected(taskId);
  return useQuery({
    queryKey: queryKeys.task(taskId),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}", {
        params: { path: { task_id: taskId } },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId),
    refetchInterval: (activeQuery) => {
      if (options?.pollWhileRunning !== true || streamConnected) return false;
      return isRunActive(activeQuery.state.data) ? slowWhileFailing(15_000, activeQuery) : false;
    },
  });
}

/**
 * `GET /api/v1/tasks/{task_id}/check-ins` — the derived pending card
 * (`status=pending`, the default) or the durable steering history
 * (`status=all`). `options.enabled`/`options.refetchInterval` let a caller
 * outside the workspace (the AppShell nav badge) poll cheaply for a pending
 * check-in without a live-run stream connection of its own.
 */
export function useCheckIns(
  taskId: string,
  status?: "pending" | "all",
  options?: { enabled?: boolean; refetchInterval?: number | false },
) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.checkIns(taskId, status),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/check-ins", {
        params: { path: { task_id: taskId }, query: { status } },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId) && (options?.enabled ?? true),
    refetchInterval: options?.refetchInterval,
  });
}

// --- Read-model hooks -----------------------------------
//
// These resources landed in the generated contract mid-build (a backend
// slice building `policy_atlas.api.read_models` concurrently with this
// one) — `gen/types.ts` now exposes `funnel`/`landscape`/`evidence`/
// `findings`/`decisions`/`artefact` alongside `groups`/`coverage` (the
// latter two aren't named in the task brief's hook list and are left for
// whichever view first needs them). Each hook below is typed straight off
// the generated `paths`, so if the backend's read-model logic still 404s
// in practice, that's an ordinary query error surfaced through
// `useQuery`'s `error` — not a typecheck-time concern.

/** `GET /api/v1/tasks/{task_id}/funnel` — the durable
 *  acquisition-to-citation funnel, whole-object. */
export function useFunnel(taskId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.funnel(taskId),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/funnel", {
        params: { path: { task_id: taskId } },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId),
  });
}

/** `GET /api/v1/tasks/{task_id}/landscape` — screened-in-only
 *  distributions, whole-object. */
export function useLandscape(taskId: string, scope?: "cited") {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.landscape(taskId, scope),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/landscape", {
        params: { path: { task_id: taskId }, query: scope !== undefined ? { scope } : undefined },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId),
  });
}

/** `GET /api/v1/tasks/{task_id}/evidence` — paginated source list
 *  with the status ladder. */
export function useEvidence(taskId: string, query?: EvidenceQuery) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.evidence(taskId, query),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/evidence", {
        params: { path: { task_id: taskId }, query },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId),
  });
}

/** `GET /api/v1/tasks/{task_id}/findings` — paginated IOF/ICF
 *  findings. */
export function useFindings(taskId: string, query?: FindingsQuery) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.findings(taskId, query),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/findings", {
        params: { path: { task_id: taskId }, query },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId),
  });
}

/** `GET /api/v1/tasks/{task_id}/sources/{source_id}/records` — on an
 *  options-scoping task, the document's intervention profile records under
 *  the options, one per (option, record); one option's only with `optionId`.
 * Enable it only on a scoping task. */
export function useSourceRecords(
  taskId: string,
  sourceId: string | null,
  optionId?: string | null,
  options?: { enabled?: boolean },
) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.sourceRecords(taskId, sourceId ?? "", optionId),
    queryFn: async () => {
      if (!sourceId) return undefined;
      const { data, error, response } = await client.GET(
        "/api/v1/tasks/{task_id}/sources/{source_id}/records",
        {
          params: {
            path: { task_id: taskId, source_id: sourceId },
            query: optionId ? { option_id: optionId } : undefined,
          },
        },
      );
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId && sourceId) && (options?.enabled ?? true),
  });
}

/** `GET /api/v1/tasks/{task_id}/sources/{source_id}` — one source's
 * provenance, latest citations and dossier detail. */
export function useSourceDossier(taskId: string, sourceId: string | null) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.sourceDossier(taskId, sourceId ?? ""),
    queryFn: async () => {
      if (!sourceId) return undefined;
      const { data, error, response } = await client.GET(
        "/api/v1/tasks/{task_id}/sources/{source_id}",
        { params: { path: { task_id: taskId, source_id: sourceId } } },
      );
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId && sourceId),
  });
}

/** `GET /api/v1/tasks/{task_id}/decisions` — paginated decision log
 *  (`steering_history` + allowlisted events). */
export function useDecisions(taskId: string, query?: PageQuery, refetchInterval?: number) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.decisions(taskId, query?.page, query?.page_size),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/decisions", {
        params: { path: { task_id: taskId }, query },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId),
    refetchInterval,
  });
}

/** `GET /api/v1/tasks/{task_id}/task-agent-turns` — the durable,
 * paginated task_agent transcript in ascending `turn_index` order. */
export function useTaskAgentTurns(taskId: string, query?: PageQuery) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.taskAgentTurns(taskId, query?.page, query?.page_size),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/task-agent-turns", {
        params: { path: { task_id: taskId }, query },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId),
  });
}

/** `GET /api/v1/tasks/{task_id}/conversations` — the task chat and
 * task_agent-conversation library. `options.enabled` lets the public task view
 * keep the hook mounted without issuing the non-public request. No stream
 * carries a chat's changes (a title that lands after its turn's stream has
 * closed), so the list is fresh for 30 s and read again on mount or focus
 * after, as other data is, not held until the task's stream marks it. */
export function useConversations(
  taskId: string,
  query?: ConversationQuery,
  options?: { enabled?: boolean },
) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.conversations(taskId, query),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/conversations", {
        params: { path: { task_id: taskId }, query },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId) && (options?.enabled ?? true),
    staleTime: 30_000,
  });
}

/** `GET /api/v1/conversations/{conversation_id}` — one URL-addressable
 * conversation's durable metadata. */
export function useConversation(conversationId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.conversation(conversationId),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/conversations/{conversation_id}", {
        params: { path: { conversation_id: conversationId } },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(conversationId),
  });
}

/** Server page-size cap for `.../turns` (`PAGE_SIZE_MAX`, `contract/common.py`) —
 *  requesting it directly means a chat past the 50-row default page still
 *  fetches its newest turns in one extra round trip at most. */
const CHAT_TURNS_PAGE_SIZE = 200;

/** `GET /api/v1/conversations/{conversation_id}/turns` — a chat's durable
 *  ascending turn transcript, fully paginated: the server only ever returns
 *  one page (default 50 rows), so a chat past that length silently lost its
 *  newest turns until this loop walked every page and accumulated them. The
 *  enrichment poll's find-by-id (`store/conversations.ts`) reads this same
 *  query, so it inherits the fix for free. */
export function useChatTurns(conversationId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.chatTurns(conversationId),
    queryFn: async () => {
      const turns: components["schemas"]["ChatTurnOut"][] = [];
      let page = 1;
      let pagination: components["schemas"]["PageMeta"] | undefined;
      for (;;) {
        const { data, error, response } = await client.GET("/api/v1/conversations/{conversation_id}/turns", {
          params: { path: { conversation_id: conversationId }, query: { page, page_size: CHAT_TURNS_PAGE_SIZE } },
        });
        if (error) throw apiError(error, response);
        turns.push(...data.data);
        pagination = data.pagination;
        if (data.data.length < CHAT_TURNS_PAGE_SIZE || turns.length >= data.pagination.total_items) break;
        page += 1;
      }
      return { data: turns, pagination: pagination! };
    },
    enabled: Boolean(conversationId),
  });
}

/** `GET .../plan` — the approved plan or the latest durable draft. A 404 is a
 * normal pre-conversation state and resolves to `null`, never an error. */
export function usePlan(taskId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.plan(taskId),
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/tasks/{task_id}/plan",
        { params: { path: { task_id: taskId } } },
      );
      if (response.status === 404) return null;
      if (error) throw apiError(error, response);
      return data ?? null;
    },
    enabled: Boolean(taskId),
  });
}

/** `GET /api/v1/tasks/{task_id}/runs` — paginated run blocks for the
 * task_agent-thread composition model. */
/** `parentless` keeps only the task's own walks — no
 *  option searches, no child walks. */
interface RunsQuery extends PageQuery {
  parentless?: boolean;
}

export function useRuns(taskId: string, query?: RunsQuery, refetchInterval?: number) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.runs(taskId, query?.page, query?.page_size, query?.parentless),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/runs", {
        params: { path: { task_id: taskId }, query },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId),
    refetchInterval,
  });
}

/** `GET /api/v1/tasks/{task_id}/artefact` — the latest persisted
 *  synthesis artefact (sections, span-anchored claims, citations), or a
 *  shaped absence, whole-object. */
export function useArtefact(taskId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.artefact(taskId),
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/tasks/{task_id}/artefact",
        { params: { path: { task_id: taskId } } },
      );
      // No artefact yet is a normal pre-synthesis state, not an error — a
      // thrown 404 here retries four times and holds a blank skeleton for
      // ~10s on a fresh task.
      if (response.status === 404) return null;
      if (error) throw apiError(error, response);
      return data ?? null;
    },
    enabled: Boolean(taskId),
  });
}

/** `GET /api/v1/tasks/{task_id}/coverage` — the composed one-line
 *  coverage sentence (stop condition + adequacy), carrying its base. */
export function useCoverage(taskId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: [...queryKeys.taskRoot(taskId), "coverage"] as const,
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/tasks/{task_id}/coverage",
        { params: { path: { task_id: taskId } } },
      );
      // No coverage record yet (nothing has run) is a normal state.
      if (response.status === 404) return null;
      if (error) throw apiError(error, response);
      return data ?? null;
    },
    enabled: Boolean(taskId),
  });
}

/** `GET /api/v1/tasks/{task_id}/groups` — grouping facets. */
export function useGroups(taskId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: [...queryKeys.taskRoot(taskId), "groups"] as const,
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/groups", {
        params: { path: { task_id: taskId } },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId),
  });
}

// --- Longlist --------------------------------------

/** `GET /api/v1/tasks/{task_id}/options/{option_id}` — one option's card,
 *  assembled. A 404 is treated as absence, not an error. */
export function useOption(taskId: string, optionId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: [...queryKeys.taskRoot(taskId), "options", optionId] as const,
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/tasks/{task_id}/options/{option_id}",
        { params: { path: { task_id: taskId, option_id: optionId } } },
      );
      if (response.status === 404) return null;
      if (error) throw apiError(error, response);
      return data ?? null;
    },
    enabled: Boolean(taskId) && Boolean(optionId),
  });
}

/** `GET .../options/{option_id}/assessment` — an option's latest assessment:
 *  its state, basis and page; null when it has none. Under the option's key,
 *  so the run stream's child-walk refresh reaches it. */
export function useOptionAssessment(taskId: string, optionId: string, options?: { enabled?: boolean }) {
  const client = useApiClient();
  return useQuery({
    queryKey: [...queryKeys.taskRoot(taskId), "options", optionId, "assessment"] as const,
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/options/{option_id}/assessment", {
        params: { path: { task_id: taskId, option_id: optionId } },
      });
      if (response.status === 404) return null;
      if (error) throw apiError(error, response);
      return data ?? null;
    },
    enabled: Boolean(taskId) && Boolean(optionId) && (options?.enabled ?? true),
  });
}

/** `GET /api/v1/tasks/{task_id}/report` — the task's report, or why there is none. */
export function useTaskReport(taskId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: [...queryKeys.taskRoot(taskId), "report"] as const,
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/report", {
        params: { path: { task_id: taskId } },
      });
      if (error) throw apiError(error, response);
      return data;
    },
    enabled: Boolean(taskId),
  });
}

/** `GET /api/v1/tasks/{task_id}/options` — every option row of a scoping
 *  task with its own search's status, served from the end of the suggest
 *  stage while the longlist is still being built. An empty
 *  list before suggest; a 404 is treated as absence. Keyed
 *  `["tasks", id, "options"]`: the run stream refreshes that prefix on a
 *  child walk's frames, and the whole task on the walk's own. */
export function useOptions(taskId: string, options?: { enabled?: boolean }) {
  const client = useApiClient();
  return useQuery({
    queryKey: [...queryKeys.taskRoot(taskId), "options"] as const,
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/options", {
        params: { path: { task_id: taskId } },
      });
      if (response.status === 404) return null;
      if (error) throw apiError(error, response);
      return data ?? null;
    },
    enabled: Boolean(taskId) && (options?.enabled ?? true),
  });
}

/** `GET /api/v1/tasks/{task_id}/longlist` — an options-scoping task's
 *  longlist, or `null` while none exists. The `useArtefact`
 *  shape: a 404 is the normal pre-longlist state, not an error. Keyed under
 *  the task root so the run stream's invalidation refreshes it. */
export function useLonglist(taskId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: [...queryKeys.taskRoot(taskId), "longlist"] as const,
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/tasks/{task_id}/longlist",
        { params: { path: { task_id: taskId } } },
      );
      if (response.status === 404) return null;
      if (error) throw apiError(error, response);
      return data ?? null;
    },
    enabled: Boolean(taskId),
  });
}

/** `GET /api/v1/tasks/{task_id}/baseline` — the baseline's stored measures
 *  (removed ones included), drivers, powers and basis, and whether the
 *  measures can be corrected now; null before a baseline is stored. */
export function useBaseline(taskId: string) {
  const client = useApiClient();
  return useQuery({
    queryKey: [...queryKeys.taskRoot(taskId), "baseline"] as const,
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/baseline", {
        params: { path: { task_id: taskId } },
      });
      if (response.status === 404) return null;
      if (error) throw apiError(error, response);
      return data ?? null;
    },
    enabled: Boolean(taskId),
  });
}

type TocGraph = components["schemas"]["TocGraphOut"];

/** Whether the draft or the evidence check is still running: the theory's polling rule. */
const tocBusy = (status: TocGraph["check_status"] | undefined) => status === "drafting" || status === "checking";

/** `GET /api/v1/tasks/{task_id}/toc` — the graph. The task's stream says
 *  when the draft, the check or a review changes it; while that stream is
 *  not connected, it is read every 5 s while one of them runs. */
export function useToc(taskId: string) {
  const client = useApiClient();
  const streamConnected = useTaskStreamConnected(taskId);
  return useQuery({
    queryKey: queryKeys.toc(taskId),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/toc", {
        params: { path: { task_id: taskId } },
      });
      if (response.status === 404) return null;
      if (error) throw apiError(error, response);
      return data ?? null;
    },
    enabled: Boolean(taskId),
    refetchInterval: (activeQuery) => {
      const data = activeQuery.state.data;
      if (streamConnected) return false;
      return tocBusy(data?.check_status) || data?.reviewing === true ? slowWhileFailing(5_000, activeQuery) : false;
    },
  });
}

/** `GET /api/v1/tasks/{task_id}/toc/evidence/{evidence_id}/context` — one
 *  document's quote highlighted in its passage; fetched when its sheet opens. */
export function useTocDocumentContext(taskId: string, evidenceId: string | null, quote?: string | null) {
  const client = useApiClient();
  return useQuery({
    enabled: evidenceId !== null,
    queryKey: [...queryKeys.tocEvidence(taskId), "context", evidenceId, quote ?? null] as const,
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/toc/evidence/{evidence_id}/context", {
        params: { path: { task_id: taskId, evidence_id: evidenceId ?? "" }, query: quote ? { quote } : {} },
      });
      if (data === undefined) throw apiError(error, response);
      return data;
    },
  });
}

/** `GET /api/v1/tasks/{task_id}/toc/evidence` — every judged document and
 *  case study; read again on the same rule as the graph. */
export function useTocEvidence(taskId: string) {
  const client = useApiClient();
  const queryClient = useQueryClient();
  const streamConnected = useTaskStreamConnected(taskId);
  return useQuery({
    queryKey: queryKeys.tocEvidence(taskId),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/toc/evidence", {
        params: { path: { task_id: taskId } },
      });
      if (response.status === 404) return null;
      if (error) throw apiError(error, response);
      return data ?? null;
    },
    enabled: Boolean(taskId),
    refetchInterval: (activeQuery) =>
      !streamConnected && tocBusy(queryClient.getQueryData<TocGraph | null>(queryKeys.toc(taskId))?.check_status)
        ? slowWhileFailing(5_000, activeQuery)
        : false,
  });
}

/** `GET /api/v1/tasks/{task_id}/toc/uploads` — the task's diagrams that were read, oldest first. */
export function useTocUploads(taskId: string, enabled: boolean) {
  const client = useApiClient();
  return useQuery({
    queryKey: [...queryKeys.toc(taskId), "uploads"],
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/toc/uploads", { params: { path: { task_id: taskId } } });
      if (error) throw apiError(error, response);
      return data ?? [];
    },
    enabled: Boolean(taskId) && enabled,
  });
}

/** `GET .../toc/uploads/{upload_id}` — the user's original diagram as a file:
 * fetched with the user's login, never public. */
export function useTocUploadFile(taskId: string, uploadId: string | null | undefined) {
  const client = useApiClient();
  return useQuery({
    queryKey: [...queryKeys.toc(taskId), "upload", uploadId],
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/toc/uploads/{upload_id}", {
        params: { path: { task_id: taskId, upload_id: uploadId as string } },
        parseAs: "blob",
      });
      if (error) throw apiError(error, response);
      return data as unknown as Blob;
    },
    enabled: Boolean(taskId) && Boolean(uploadId),
    staleTime: Infinity,
  });
}

/** `GET /api/v1/tasks/{task_id}/toc/history` — who changed what. Editors only. */
export function useTocHistory(taskId: string, enabled: boolean) {
  const client = useApiClient();
  return useQuery({
    queryKey: queryKeys.tocHistory(taskId),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/toc/history", {
        params: { path: { task_id: taskId } },
      });
      if (error) throw apiError(error, response);
      return data ?? [];
    },
    enabled: Boolean(taskId) && enabled,
  });
}

/** `GET /api/v1/tasks/{task_id}/toc/proposals` — open suggestions. Editors only.
 *  The review's end on the task's stream reads it again; while that stream
 *  is not connected, it is read every 4 s while a review is expected. */
export function useTocProposals(taskId: string, enabled: boolean, polling: boolean) {
  const client = useApiClient();
  const streamConnected = useTaskStreamConnected(taskId);
  return useQuery({
    queryKey: queryKeys.tocProposals(taskId),
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/v1/tasks/{task_id}/toc/proposals", {
        params: { path: { task_id: taskId } },
      });
      if (error) throw apiError(error, response);
      return data ?? [];
    },
    enabled: Boolean(taskId) && enabled,
    refetchInterval: (activeQuery) => (polling && !streamConnected ? slowWhileFailing(4_000, activeQuery) : false),
  });
}
