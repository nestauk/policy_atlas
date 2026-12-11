import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import createClient from "openapi-fetch";
import { useMemo } from "react";

import { createAuthMiddleware } from "../api/authMiddleware";
import type { components, paths } from "../api/gen/types-ops";
import { useAuth } from "../auth";
import type { AuthApi } from "../auth/types";
import { capabilityLabel } from "../lib/capabilities";

export type Person = components["schemas"]["PersonOut"];
export type LimitSource = components["schemas"]["LimitSourceOut"];
export type Organisation = components["schemas"]["OrganisationOut"];
export type AccessRequest = components["schemas"]["RequestOut"];
export type Requests = components["schemas"]["RequestsOut"];
export type ActionResult = components["schemas"]["ActionResult"];
export type Cohort = components["schemas"]["CohortOut"];
export type CohortSave = components["schemas"]["CohortSave"];
export type InviteLink = components["schemas"]["InviteLinkOut"];
export type SelfSignup = components["schemas"]["SelfSignupPageOut"];
export type ImportRow = components["schemas"]["ImportRow"];
export type ImportProblem = components["schemas"]["ImportProblem"];
export type Audience = components["schemas"]["AudienceIn"];
export type AnnouncementKind = components["schemas"]["AnnouncementTestIn"]["kind"];
export type AnnouncementMessage = Omit<components["schemas"]["AnnouncementTestIn"], "kind">;
export type RecipientPreview = components["schemas"]["AnnouncementRecipientsOut"];
export type AnnouncementSummary = components["schemas"]["AnnouncementSummaryOut"];
export type AnnouncementDetail = components["schemas"]["AnnouncementDetailOut"];
export type AnnouncementResult = components["schemas"]["AnnouncementResultOut"];
export type DraftFields = components["schemas"]["AnnouncementDraftIn"];
export type AnnouncementDraft = components["schemas"]["AnnouncementDraftOut"];
export type AnnouncementDraftSummary = components["schemas"]["AnnouncementDraftSummaryOut"];
/** One subject's own setting for each feature: true on, false off, null inherit. */
export type FeatureSettings = components["schemas"]["FeatureSettings"];
export type FeatureKey = keyof FeatureSettings;
export type Features = components["schemas"]["FeaturesOut"];
export type FeatureSubject = components["schemas"]["FeatureSubjectOut"];

/** No setting on any feature: the subject inherits each one. */
export const noFeatures = (): FeatureSettings => ({ evidence_search: null, options_scoping: null, theory_of_change: null });

/**
 * What a person gets for one feature without a setting of their own, by the
 * server's rule: their cohorts with a setting (on wins; the first by name
 * gives the source), then their organisation, then the default.
 *
 * Args:
 *   person: The person.
 *   key: The feature.
 *   cohorts: Every cohort; only the person's own are read.
 *   org: The person's organisation, if any.
 *   enabledByDefault: The feature's default.
 *
 * Returns:
 *   Whether the feature is on, and where that answer came from.
 */
export function inheritedFeature(
  person: Person,
  key: FeatureKey,
  cohorts: readonly Cohort[],
  org: Organisation | undefined,
  enabledByDefault: boolean,
): { enabled: boolean; source: LimitSource } {
  const set = cohorts
    .filter((cohort) => person.cohorts.some((own) => own.cohort_id === cohort.cohort_id) && cohort.features[key] != null)
    .sort((a, b) => a.name.localeCompare(b.name));
  const cohort = set.find((entry) => entry.features[key] === true) ?? set[0];
  if (cohort !== undefined) return { enabled: cohort.features[key] === true, source: { kind: "cohort", name: cohort.name } };
  const fromOrg = org?.features[key];
  if (org !== undefined && fromOrg != null) return { enabled: fromOrg, source: { kind: "organisation", name: org.name } };
  return { enabled: enabledByDefault, source: { kind: "default" } };
}

/** A refused or failed ops call: the HTTP status (0 for no answer) and the
 *  error envelope's code, message and details. */
export class OpsApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

/**
 * The ops pages' typed client (plan P2): always the page's own origin, which
 * serves `/api/v1/ops/*` too. It ignores `VITE_API_BASE_URL`, which points the
 * public app's build at the API host. The shared auth middleware adds the
 * bearer token and retries once after a silent refresh on a 401.
 */
export function createOpsApiClient(auth: AuthApi) {
  const client = createClient<paths>({ baseUrl: globalThis.location?.origin ?? "" });
  client.use(createAuthMiddleware(auth));
  return client;
}

export type OpsClient = ReturnType<typeof createOpsApiClient>;

export function useOpsClient(): OpsClient {
  const auth = useAuth();
  return useMemo(() => createOpsApiClient(auth), [auth]);
}

/** Resolve an openapi-fetch call to its data, or throw `OpsApiError`. */
export async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let result: { data?: T; error?: unknown; response: Response };
  try {
    result = await call;
  } catch {
    throw new OpsApiError(0, "network", "");
  }
  if (!result.response.ok || result.data === undefined) {
    const body = result.error as { error?: { code?: string; message?: string; details?: unknown } } | undefined;
    throw new OpsApiError(
      result.response.status,
      body?.error?.code ?? "",
      body?.error?.message ?? "",
      body?.error?.details,
    );
  }
  return result.data;
}

/** Resolve a call that answers 204 No Content, or throw `OpsApiError` with the server's code and message. */
export async function unwrapEmpty(
  call: Promise<{ error?: unknown; response: Response }>,
): Promise<void> {
  await unwrap(call.then((result) => (result.response.ok ? { ...result, data: null } : result)));
}

/** The HTTP status behind a query or mutation error, or null. */
export function errorStatus(error: unknown): number | null {
  return error instanceof OpsApiError ? error.status : null;
}

const OPS = ["ops"] as const;
const PEOPLE = [...OPS, "people"] as const;
const ORGANISATIONS = [...OPS, "organisations"] as const;
const REQUESTS = [...OPS, "requests"] as const;
const COHORTS = [...OPS, "cohorts"] as const;
const ANNOUNCEMENTS = [...OPS, "announcements"] as const;
const DRAFTS = [...OPS, "announcement-drafts"] as const;
const FEATURES = [...OPS, "features"] as const;
const INVITE_LINKS = [...OPS, "invite-links"] as const;
const SELF_SIGNUP = [...OPS, "self-signup"] as const;

export function usePeople() {
  const client = useOpsClient();
  return useQuery({ queryKey: PEOPLE, queryFn: () => unwrap(client.GET("/api/v1/ops/people")) });
}

export function useOrganisations() {
  const client = useOpsClient();
  return useQuery({
    queryKey: ORGANISATIONS,
    queryFn: () => unwrap(client.GET("/api/v1/ops/organisations")),
  });
}

export function useCohorts() {
  const client = useOpsClient();
  return useQuery({ queryKey: COHORTS, queryFn: () => unwrap(client.GET("/api/v1/ops/cohorts")) });
}

export function useInviteLinks() {
  const client = useOpsClient();
  return useQuery({ queryKey: INVITE_LINKS, queryFn: () => unwrap(client.GET("/api/v1/ops/invite-links")) });
}

/** The self-signup switch and the listed domains. */
export function useSelfSignup() {
  const client = useOpsClient();
  return useQuery({ queryKey: SELF_SIGNUP, queryFn: () => unwrap(client.GET("/api/v1/ops/self-signup")) });
}

/** Create a cohort (no id) or replace one's details. */
export function useSaveCohort() {
  return useOpsAction((client, { cohortId, body }: { cohortId: string | null; body: CohortSave }) =>
    cohortId === null
      ? unwrap(client.POST("/api/v1/ops/cohorts", { body }))
      : unwrap(client.POST("/api/v1/ops/cohorts/{cohort_id}", { params: { path: { cohort_id: cohortId } }, body })),
  );
}

export function useCohortQuota(cohortId: string) {
  return useOpsAction((client, body: QuotaValues) =>
    unwrap(
      client.POST("/api/v1/ops/cohorts/{cohort_id}/quota", { params: { path: { cohort_id: cohortId } }, body }),
    ),
  );
}

export function useDeleteCohort() {
  return useOpsAction((client, cohortId: string) =>
    unwrapEmpty(client.DELETE("/api/v1/ops/cohorts/{cohort_id}", { params: { path: { cohort_id: cohortId } } })),
  );
}

/** Delete an organisation nothing points at; the server says what is still in one that is used. */
export function useDeleteOrganisation() {
  return useOpsAction((client, orgId: string) =>
    unwrapEmpty(client.DELETE("/api/v1/ops/organisations/{org_id}", { params: { path: { org_id: orgId } } })),
  );
}

/** Add the people to a cohort, or take them out of it. */
export function useCohortMembers(path: "/api/v1/ops/people/cohort-add" | "/api/v1/ops/people/cohort-remove") {
  return useOpsAction((client, body: { user_ids: string[]; cohort_id: string }) => unwrap(client.POST(path, { body })));
}

/** The waitlist; with `rejected`, the rejected requests too (kept as a record). */
export function useRequests(rejected = false) {
  const client = useOpsClient();
  return useQuery({
    queryKey: [...REQUESTS, { rejected }],
    queryFn: () => unwrap(client.GET("/api/v1/ops/requests", { params: { query: { rejected } } })),
  });
}

/**
 * One ops write. Every write may change every list (a move changes an
 * organisation's count, an approval adds a person), so each one refreshes
 * them all.
 */
export function useOpsAction<V, R>(run: (client: OpsClient, variables: V) => Promise<R>) {
  const client = useOpsClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: V) => run(client, variables),
    onSettled: () => queryClient.invalidateQueries({ queryKey: OPS }),
  });
}

/** Refresh every ops list once, after a run of writes made without `useOpsAction`. */
export function useRefreshOps() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: OPS });
}

/** A call that changes no list (a preview, a test email, a picture upload), so nothing is refreshed after it. */
export function useOpsCall<V, R>(run: (client: OpsClient, variables: V) => Promise<R>) {
  const client = useOpsClient();
  return useMutation({ mutationFn: (variables: V) => run(client, variables) });
}

export function useAnnouncements() {
  const client = useOpsClient();
  return useQuery({ queryKey: ANNOUNCEMENTS, queryFn: () => unwrap(client.GET("/api/v1/ops/announcements")) });
}

/**
 * One announcement and each person's result.
 *
 * Args:
 *   id: The announcement.
 *   refreshEvery: Given the latest answer, the milliseconds to the next read,
 *     or false to stop reading.
 */
export function useAnnouncement(id: string, refreshEvery: (data: AnnouncementDetail | undefined) => number | false) {
  const client = useOpsClient();
  return useQuery({
    queryKey: [...ANNOUNCEMENTS, id],
    queryFn: () =>
      unwrap(client.GET("/api/v1/ops/announcements/{announcement_id}", { params: { path: { announcement_id: id } } })),
    refetchInterval: (query) => refreshEvery(query.state.data),
  });
}

/** Who an announcement would go to; writes nothing. */
export function useRecipientPreview() {
  return useOpsCall((client, body: { kind: AnnouncementKind; audience: Audience }) =>
    unwrap(client.POST("/api/v1/ops/announcements/recipients", { body })),
  );
}

export function useSendTest() {
  return useOpsCall((client, body: AnnouncementMessage & { kind: AnnouncementKind }) =>
    unwrapEmpty(client.POST("/api/v1/ops/announcements/test", { body })),
  );
}

export function useUploadImage() {
  return useOpsCall((client, body: { content_type: "image/png" | "image/jpeg"; data_base64: string }) =>
    unwrap(client.POST("/api/v1/ops/announcement-images", { body })),
  );
}

/**
 * Send: on 409 `recipients_changed` the error's `details` is the new preview;
 * with a `draft_id` (and the `draft_version` the page last saw) the server
 * deletes that draft with the send, or answers 409 `draft_changed` for an
 * older version or `draft_gone`, and sends nothing.
 */
export function useSendAnnouncement() {
  return useOpsAction(
    (
      client,
      body: AnnouncementMessage & {
        kind: AnnouncementKind;
        audience: Audience;
        fingerprint: string;
        draft_id?: string | null;
        draft_version?: number | null;
      },
    ) => unwrap(client.POST("/api/v1/ops/announcements", { body })),
  );
}

/** The drafts every operator can see, most recently saved first. */
export function useAnnouncementDrafts() {
  const client = useOpsClient();
  return useQuery({ queryKey: DRAFTS, queryFn: () => unwrap(client.GET("/api/v1/ops/announcement-drafts")) });
}

/** One draft to open; read once, as the form then holds the text. */
export function useAnnouncementDraft(id: string) {
  const client = useOpsClient();
  return useQuery({
    queryKey: [...DRAFTS, id],
    queryFn: () =>
      unwrap(client.GET("/api/v1/ops/announcement-drafts/{draft_id}", { params: { path: { draft_id: id } } })),
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 0,
    retry: false,
  });
}

/**
 * The draft calls the compose page's autosave makes in its own order:
 * create, save and delete (each with the version last seen) and read. A save
 * or delete that finds someone else's newer version fails with 409
 * `draft_changed`; one that finds the draft gone, with 404.
 */
export function useDraftCalls() {
  const client = useOpsClient();
  const queryClient = useQueryClient();
  return useMemo(() => {
    const path = (id: string) => ({ params: { path: { draft_id: id } } });
    const listChanged = () => void queryClient.invalidateQueries({ queryKey: DRAFTS, exact: true });
    return {
      create: (body: DraftFields) =>
        unwrap(client.POST("/api/v1/ops/announcement-drafts", { body })).finally(listChanged),
      save: (id: string, body: DraftFields & { version: number }, keepalive = false) =>
        unwrap(client.PUT("/api/v1/ops/announcement-drafts/{draft_id}", { ...path(id), body, keepalive })).finally(
          listChanged,
        ),
      read: (id: string) => unwrap(client.GET("/api/v1/ops/announcement-drafts/{draft_id}", path(id))),
      remove: (id: string, version: number) =>
        unwrapEmpty(
          client.DELETE("/api/v1/ops/announcement-drafts/{draft_id}", {
            params: { path: { draft_id: id }, query: { version } },
          }),
        ).finally(listChanged),
    };
  }, [client, queryClient]);
}

export function useRetryAnnouncement() {
  return useOpsAction((client, id: string) =>
    unwrapEmpty(
      client.POST("/api/v1/ops/announcements/{announcement_id}/retry", { params: { path: { announcement_id: id } } }),
    ),
  );
}

/** The bulk routes that take only the subjects. */
export type BulkPath =
  | "/api/v1/ops/people/de-enrol"
  | "/api/v1/ops/people/deactivate"
  | "/api/v1/ops/people/reactivate"
  | "/api/v1/ops/people/resend";

export function useBulk(path: BulkPath) {
  return useOpsAction((client, userIds: string[]) =>
    unwrap(client.POST(path, { body: { user_ids: userIds } })),
  );
}

export function useEnrol() {
  return useOpsAction((client, body: { user_ids: string[]; org_id: string }) =>
    unwrap(client.POST("/api/v1/ops/people/enrol", { body })),
  );
}

/** A quota form's two fields: a number, or null to inherit. */
export interface QuotaValues {
  task_quota_per_year: number | null;
  runs_per_user: number | null;
}

export function usePeopleQuota() {
  return useOpsAction((client, body: QuotaValues & { user_ids: string[] }) =>
    unwrap(client.POST("/api/v1/ops/people/quota", { body })),
  );
}

export function useOrganisationQuota(orgId: string) {
  return useOpsAction((client, body: QuotaValues) =>
    unwrap(
      client.POST("/api/v1/ops/organisations/{org_id}/quota", {
        params: { path: { org_id: orgId } },
        body,
      }),
    ),
  );
}

/** The features' defaults, counts and order, and every subject with a setting of its own. */
export function useFeatures() {
  const client = useOpsClient();
  return useQuery({ queryKey: FEATURES, queryFn: () => unwrap(client.GET("/api/v1/ops/features")) });
}

/**
 * A write that answers with the whole Features page. The answer replaces the
 * page's data at once, so a confirmed change shows before the lists refresh.
 */
function useFeaturesWrite<V>(run: (client: OpsClient, variables: V) => Promise<Features>) {
  const client = useOpsClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: V) => run(client, variables),
    onSuccess: (data) => queryClient.setQueryData(FEATURES, data),
    // After a success the cache already holds the answer, so the features query is left as it is.
    onSettled: (_data, error) =>
      queryClient.invalidateQueries({
        queryKey: OPS,
        predicate: error === null ? (query) => query.queryKey[1] !== FEATURES[1] : undefined,
      }),
  });
}

export function useFeatureDefault() {
  return useFeaturesWrite((client, { feature, enabled }: { feature: string; enabled: boolean }) =>
    unwrap(client.POST("/api/v1/ops/features/{feature}/default", { params: { path: { feature } }, body: { enabled } })),
  );
}

/** Save the order of the features on the product's New page: every key once. */
export function useFeatureOrder() {
  return useFeaturesWrite((client, features: string[]) =>
    unwrap(client.POST("/api/v1/ops/features/order", { body: { features } })),
  );
}

export function usePeopleFeatures() {
  return useOpsAction((client, body: FeatureSettings & { user_ids: string[] }) =>
    unwrap(client.POST("/api/v1/ops/people/features", { body })),
  );
}

export function useCohortFeatures(cohortId: string) {
  return useOpsAction((client, body: FeatureSettings) =>
    unwrap(client.POST("/api/v1/ops/cohorts/{cohort_id}/features", { params: { path: { cohort_id: cohortId } }, body })),
  );
}

export function useOrganisationFeatures(orgId: string) {
  return useOpsAction((client, body: FeatureSettings) =>
    unwrap(client.POST("/api/v1/ops/organisations/{org_id}/features", { params: { path: { org_id: orgId } }, body })),
  );
}

/** A feature's name from a key the server sent; an unknown key shows as itself. */
export const featureName = (key: string): string => capabilityLabel(key);

/** Where a limit came from, in the pages' words: "this person", a name, "the default", "administrator". */
export function sourceLabel(source: LimitSource): string {
  if (source.kind === "person") return "this person";
  if (source.kind === "default") return "the default";
  if (source.kind === "administrator") return "administrator";
  return source.name ?? source.kind;
}

/**
 * The settings defaults, which no route reports directly: the limits of a
 * person with no override of their own and none from their organisation
 * and who is not an administrator (exempt from both).
 * `undefined` when no such person is listed. Matched on the source's fixed
 * kind, never its name: a cohort may be called "the default".
 */
export function inferDefaults(
  people: readonly Person[],
): { tasks: number | null | undefined; runs: number | null | undefined } {
  const tasks = people.find((person) => person.limits.task_quota_from.kind === "default");
  const runs = people.find((person) => person.limits.runs_from.kind === "default");
  return { tasks: tasks?.limits.task_quota_per_year, runs: runs?.limits.runs_per_user };
}
