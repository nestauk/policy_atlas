import { createElement, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "../auth/AuthContext";
import type { AuthApi } from "../auth/types";
import { useReportMissingPaper } from "./feedback";
import { FrameBusContext, STREAM_RESULT_GIVE_UP_MS, type SubscribeFrames } from "./frameBus";
import {
  taskNameFromQuestion,
  uploadMessage,
  useAddOption,
  useAnswerCheckIn,
  useArchiveProject,
  useCreateTask,
  usePatchPlan,
  useTaskAgentTurn,
  useTocUpload,
  useUpdateProject,
  useUpdateTask,
} from "./mutations";
import type { SseFrame } from "./sseFrame";
import { useRefreshShortlistNote } from "../views/longlist/shortlistNote";

describe("taskNameFromQuestion", () => {
  it("drops a trailing question mark", () => {
    expect(taskNameFromQuestion("What works?")).toBe("What works");
  });

  it("collapses whitespace", () => {
    expect(taskNameFromQuestion("What   works   best?")).toBe("What works best");
  });

  it("returns short questions unchanged", () => {
    expect(taskNameFromQuestion("Short question")).toBe("Short question");
  });

  it("clips long questions on a word boundary with an ellipsis, never exceeding the max by more than the ellipsis", () => {
    const long = "word ".repeat(30).trim();
    const max = 80;
    const result = taskNameFromQuestion(long, max);
    expect(result.endsWith("…")).toBe(true);
    expect(result.length).toBeLessThanOrEqual(max + 1);
    expect(result.slice(0, -1)).not.toMatch(/\s$/);
  });
});

// Cross-family cache invalidation: a project-family
// mutation must reach the task family (and vice versa), or a scoped list
// keeps showing pre-mutation rows until an unrelated refetch. Invalidation
// is asserted by prefix (`["projects"]`/`["tasks"]`, not the full
// filtered key), which is what makes it cover every `scope` variant
// currently cached.
function makeAuth(): AuthApi {
  return {
    getAccessToken: async () => "token-a",
    signIn: () => undefined,
    signOut: () => undefined,
    onUnauthenticated: () => undefined,
    user: { sub: "user-1" },
    status: "authenticated",
  };
}

function wrapper(queryClient: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return createElement(
      AuthContext.Provider,
      { value: makeAuth() },
      createElement(QueryClientProvider, { client: queryClient }, children),
    );
  };
}

beforeEach(() => {
  vi.stubEnv("VITE_API_BASE_URL", "http://localhost:3000");
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("cross-family cache invalidation", () => {
  it("useUpdateProject invalidates both the project and task families", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            project_id: "p1",
            name: "Housing",
            description: null,
            created_at: "2026-01-01T00:00:00Z",
            task_count: 2,
            visibility: "private",
            is_owner: true,
            owner_display: "Ada Lovelace",
          }),
          { headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    const { result } = renderHook(() => useUpdateProject("p1"), { wrapper: wrapper(queryClient) });
    result.current.mutate({ visibility: "private" });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    const invalidatedKeys = invalidateSpy.mock.calls.map((call) => call[0]?.queryKey);
    expect(invalidatedKeys).toContainEqual(["projects"]);
    expect(invalidatedKeys).toContainEqual(["tasks"]);
  });

  it("useArchiveProject posts the archive route and refreshes the projects", async () => {
    const fetchMock = vi.fn(async (input: Request | string | URL) => {
      // The request is read back from the mock's calls below.
      void input;
      return new Response(
        JSON.stringify({
          project_id: "p1",
          name: "Housing",
          description: null,
          created_at: "2026-01-01T00:00:00Z",
          task_count: 2,
          visibility: "private",
          is_owner: true,
          owner_display: "Ada Lovelace",
          archived_at: "2026-11-06T10:00:00Z",
          archived_task_count: 1,
        }),
        { headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    const { result } = renderHook(() => useArchiveProject("p1"), { wrapper: wrapper(queryClient) });
    result.current.mutate();
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    const request = fetchMock.mock.calls[0]![0] as Request;
    expect(request.method).toBe("POST");
    expect(new URL(request.url).pathname).toBe("/api/v1/projects/p1/archive");
    expect(result.current.data?.archived_at).toBe("2026-11-06T10:00:00Z");
    expect(invalidateSpy.mock.calls.map((call) => call[0]?.queryKey)).toContainEqual(["projects"]);
    // Its solo tasks were archived with it.
    expect(invalidateSpy.mock.calls.map((call) => call[0]?.queryKey)).toContainEqual(["tasks"]);
    expect(result.current.data?.archived_task_count).toBe(1);
  });

  it("useUpdateTask invalidates both the task and project families", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            task_id: "proj-1",
            name: "Task",
            status: "active",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
            latest_run: null,
            project_id: "p1",
            visibility: "org",
            is_owner: true,
            owner_display: "Ada Lovelace",
          }),
          { headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    const { result } = renderHook(() => useUpdateTask("proj-1"), { wrapper: wrapper(queryClient) });
    result.current.mutate({ project_ids: ["p1"] });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    const invalidatedKeys = invalidateSpy.mock.calls.map((call) => call[0]?.queryKey);
    expect(invalidatedKeys).toContainEqual(["tasks"]);
    expect(invalidatedKeys).toContainEqual(["projects"]);
  });

  it("useCreateTask invalidates both families when it assigns a project (the assignment changes that project's task_count)", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const request = input as Request;
        if (request.method === "POST" && request.url.endsWith("/api/v1/tasks")) {
          return new Response(
            JSON.stringify({
              task_id: "proj-1",
              name: "A question",
              status: "active",
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
              latest_run: null,
              project_id: null,
              visibility: "org",
              is_owner: true,
              owner_display: "Ada Lovelace",
            }),
            { headers: { "Content-Type": "application/json" } },
          );
        }
        if (request.method === "POST" && request.url.endsWith("/task-agent-turns")) {
          return new Response(JSON.stringify({ turn_index: 1 }), {
            headers: { "Content-Type": "application/json" },
          });
        }
        throw new Error(`unexpected fetch: ${request.method} ${request.url}`);
      }),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    const { result } = renderHook(() => useCreateTask(), { wrapper: wrapper(queryClient) });
    result.current.mutate({ question: "A question", projectId: "project-1" });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    const invalidatedKeys = invalidateSpy.mock.calls.map((call) => call[0]?.queryKey);
    expect(invalidatedKeys).toContainEqual(["tasks"]);
    expect(invalidatedKeys).toContainEqual(["projects"]);
  });
});

// The project assignment travels in the create body and is written in the
// same transaction: a refused assignment is surfaced rather than silently
// leaving a task behind, and the opening turn never fires after a refusal.
// The refusal comes back on the create itself, so no half-created state is
// left.
describe("useCreateTask — one create request carrying projects and links", () => {
  function taskResponse(extra: Record<string, unknown> = {}) {
    return new Response(
      JSON.stringify({
        task_id: "proj-1",
        name: "A question",
        status: "active",
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
        latest_run: null,
        project_ids: [],
        visibility: "org",
        is_owner: true,
        owner_display: "Ada Lovelace",
        capability: "evidence_search",
        from_task_ids: [],
        links: [],
        ...extra,
      }),
      { headers: { "Content-Type": "application/json" } },
    );
  }

  it("sends the capability, the chosen project and the links in one request", async () => {
    const bodies: unknown[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const request = input as Request;
      if (request.method === "POST" && request.url.endsWith("/api/v1/tasks")) {
        bodies.push(await request.clone().json());
        return taskResponse({ capability: "options_scoping" });
      }
      if (request.method === "POST" && request.url.endsWith("/task-agent-turns")) {
        return new Response(JSON.stringify({ turn_index: 1 }), {
          headers: { "Content-Type": "application/json" },
        });
      }
      throw new Error(`unexpected fetch: ${request.method} ${request.url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    const { result } = renderHook(() => useCreateTask(), { wrapper: wrapper(queryClient) });
    result.current.mutate({
      question: "A question",
      projectId: "project-1",
      capability: "options_scoping",
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(bodies).toEqual([
      {
        name: "A question",
        question: "A question",
        capability: "options_scoping",
        project_ids: ["project-1"],
        from_task_ids: [],
      },
    ]);
    // Exactly one task-shaped write: no follow-on PATCH.
    const taskWrites = fetchMock.mock.calls.filter(
      ([req]) => (req as Request).url.endsWith("/api/v1/tasks"),
    );
    expect(taskWrites).toHaveLength(1);
    expect(
      fetchMock.mock.calls.some(([req]) => (req as Request).method === "PATCH"),
    ).toBe(false);
  });

  it("surfaces a refused assignment instead of leaving a task behind", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const request = input as Request;
      if (request.method === "POST" && request.url.endsWith("/api/v1/tasks")) {
        return new Response(
          JSON.stringify({ error: { code: "forbidden", message: "Not the owner." } }),
          { status: 403, headers: { "Content-Type": "application/json" } },
        );
      }
      throw new Error(`unexpected fetch: ${request.method} ${request.url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    const { result } = renderHook(() => useCreateTask(), { wrapper: wrapper(queryClient) });
    result.current.mutate({ question: "A question", projectId: "project-1" });

    await waitFor(() => expect(result.current.isError).toBe(true));
    expect((result.current.error as { code?: string } | null)?.code).toBe("forbidden");

    // The opening task_agent turn never fires once the create is refused.
    const calledUrls = fetchMock.mock.calls.map(([req]) => (req as Request).url);
    expect(calledUrls.some((url) => url.includes("/task-agent-turns"))).toBe(false);
  });

  it("reads /me again when the API refuses a capability that is not enabled", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            error: { code: "capability_not_enabled", message: "This capability is not available." },
          }),
          { status: 422, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    const { result } = renderHook(() => useCreateTask(), { wrapper: wrapper(queryClient) });
    result.current.mutate({ question: "A question", capability: "options_scoping" });

    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(invalidateSpy.mock.calls.map((call) => call[0]?.queryKey)).toContainEqual(["me"]);
  });

  it("still succeeds when the caller may assign the chosen project", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const request = input as Request;
      if (request.method === "POST" && request.url.endsWith("/api/v1/tasks")) {
        return taskResponse({ project_ids: ["project-1"] });
      }
      if (request.method === "POST" && request.url.endsWith("/task-agent-turns")) {
        return new Response(JSON.stringify({ turn_index: 1 }), {
          headers: { "Content-Type": "application/json" },
        });
      }
      throw new Error(`unexpected fetch: ${request.method} ${request.url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    const { result } = renderHook(() => useCreateTask(), { wrapper: wrapper(queryClient) });
    result.current.mutate({ question: "A question", projectId: "project-1" });

    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    // The Agent tab streams the opening turn; create never posts it.
    const calledUrls = fetchMock.mock.calls.map(([req]) => (req as Request).url);
    expect(calledUrls.some((url) => url.includes("/task-agent-turns"))).toBe(false);
  });
});

// Routes that answer 202: the result arrives on the task's stream.
describe("requests whose result arrives on the task stream", () => {
  const listeners = new Set<(frame: SseFrame) => void>();
  const subscribe: SubscribeFrames = (listener) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
  };
  const send = (frame: Record<string, unknown>) => {
    for (const listener of listeners) listener(frame as unknown as SseFrame);
  };
  const stored = { occurred_at: "2026-12-10T10:00:00Z", sequence: 7 };
  const streamWrapper = (queryClient: QueryClient) => {
    const Inner = wrapper(queryClient);
    return function Wrapper({ children }: { children: ReactNode }) {
      return createElement(FrameBusContext.Provider, { value: subscribe }, createElement(Inner, null, children));
    };
  };
  const answers = (routes: Record<string, { status: number; body?: unknown }>) =>
    vi.fn(async (input: Request | string | URL) => {
      const url = input instanceof Request ? input.url : String(input);
      const route = Object.entries(routes).find(([suffix]) => url.endsWith(suffix))?.[1];
      if (route === undefined) throw new Error(`unexpected request ${url}`);
      return new Response(route.body === undefined ? null : JSON.stringify(route.body), {
        status: route.status,
        headers: { "Content-Type": "application/json" },
      });
    });
  const listening = () => waitFor(() => expect(listeners.size).toBe(1));

  afterEach(() => {
    listeners.clear();
    vi.useRealTimers();
  });

  it("a Task Agent turn's label comes first, its text grows by replacement, and the turn ends with the stored turn", async () => {
    vi.stubGlobal("fetch", answers({ "/task-agent-turns": { status: 202, body: { job_id: "j1", client_turn_id: "c1" } } }));
    const queryClient = new QueryClient();
    const { result } = renderHook(() => useTaskAgentTurn("t1"), { wrapper: streamWrapper(queryClient) });
    const heard: string[] = [];
    const turn = result.current.mutateAsync({
      message: "Add Wales",
      clientTurnId: "c1",
      onLabel: (label) => heard.push(`label:${label}`),
      onText: (text) => heard.push(text),
    });
    await listening();
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalled());
    act(() => {
      send({ type: "agent_turn.delta", ephemeral: true, client_turn_id: "c1", label: "Drafting the plan", text: "" });
      send({ type: "agent_turn.delta", ephemeral: true, client_turn_id: "c1", label: null, text: "I can" });
      send({ type: "agent_turn.delta", ephemeral: true, client_turn_id: "other", label: null, text: "Not this turn" });
      send({ type: "agent_turn.delta", ephemeral: true, client_turn_id: "c1", label: null, text: "I can search for this." });
      send({ type: "agent_turn.completed", client_turn_id: "c1", turn_index: 3, turn: { reply: "I can search for this." }, ...stored });
    });
    await expect(turn).resolves.toMatchObject({ reply: "I can search for this." });
    expect(heard).toEqual(["label:Drafting the plan", "", "I can", "I can search for this."]);
  });

  it("a failed turn throws its code, and a turn with no word for the give-up time throws lost", async () => {
    vi.stubGlobal("fetch", answers({ "/task-agent-turns": { status: 202, body: { job_id: "j1", client_turn_id: "c1" } } }));
    const queryClient = new QueryClient();
    const { result } = renderHook(() => useTaskAgentTurn("t1"), { wrapper: streamWrapper(queryClient) });
    const failed = result.current.mutateAsync({ message: "Add Wales", clientTurnId: "c1" });
    await listening();
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalled());
    act(() =>
      send({ type: "agent_turn.failed", client_turn_id: "c1", turn_index: 3, code: "model_failed", message: "The model did not answer.", ...stored }),
    );
    await expect(failed).rejects.toMatchObject({ code: "model_failed", message: "The model did not answer." });

    vi.useFakeTimers({ shouldAdvanceTime: true });
    const lost = result.current.mutateAsync({ message: "Add Wales", clientTurnId: "c2" });
    const settled = lost.catch((error: unknown) => error);
    await waitFor(() => expect(listeners.size).toBe(1));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(STREAM_RESULT_GIVE_UP_MS + 1);
    });
    expect(await settled).toMatchObject({ code: "lost" });
  });

  it("a free-text check-in answer waits for its compile, then reads the render to confirm", async () => {
    const fetchMock = answers({
      "/check-ins/k1/response": { status: 202, body: { job_id: "j9" } },
      "/check-ins/k1/compile/j9": { status: 200, body: { render: "Foreground family support.", confirm_token: "tok" } },
    });
    vi.stubGlobal("fetch", fetchMock);
    const queryClient = new QueryClient();
    const { result } = renderHook(() => useAnswerCheckIn("t1"), { wrapper: streamWrapper(queryClient) });
    const answer = result.current.mutateAsync({ checkInId: "k1", body: { kind: "free_text", text: "Family support first" } });
    await listening();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    act(() => {
      send({ type: "checkin.compiled", check_in_id: "k1", job_id: "another-job", ...stored });
      send({ type: "checkin.compiled", check_in_id: "k1", job_id: "j9", ...stored });
    });
    await expect(answer).resolves.toEqual({
      kind: "compiled",
      compiled: { render: "Foreground family support.", confirm_token: "tok" },
    });
  });

  it("a plan edit answered 202 ends with its own job's new plan, not another job's", async () => {
    vi.stubGlobal("fetch", answers({ "/tasks/t1/plan": { status: 202, body: { job_id: "j5" } } }));
    const queryClient = new QueryClient();
    const { result } = renderHook(() => usePatchPlan("t1"), { wrapper: streamWrapper(queryClient) });
    const body = { scoping: { your_options: [{ text: "Free school meals" }] } };
    let settled = false;

    const patched = result.current.mutateAsync(body).finally(() => {
      settled = true;
    });
    await listening();
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledTimes(1));
    act(() => send({ type: "plan.updated", job_id: "another-job", version: 3, plan: null, scoping: null, toc: null, ...stored }));
    act(() => send({ type: "plan.updated", job_id: null, version: 3, plan: null, scoping: null, toc: null, ...stored }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(settled).toBe(false);
    act(() => send({ type: "plan.updated", job_id: "j5", version: 4, plan: null, scoping: null, toc: null, ...stored }));
    await expect(patched).resolves.toBeUndefined();
  });

  it("a plan edit that fails carries the job's code and the server's message, or the generic words when it has none", async () => {
    vi.stubGlobal("fetch", answers({ "/tasks/t1/plan": { status: 202, body: { job_id: "j5" } } }));
    const queryClient = new QueryClient();
    const { result } = renderHook(() => usePatchPlan("t1"), { wrapper: streamWrapper(queryClient) });
    const body = { scoping: { your_options: [{ text: "Free school meals" }] } };

    const refused = result.current.mutateAsync(body);
    await listening();
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledTimes(1));
    act(() =>
      send({ type: "plan.patch_failed", job_id: "j5", code: "option_design_failed", message: "No design came back for one option.", ...stored }),
    );
    await expect(refused).rejects.toMatchObject({ code: "option_design_failed", message: "No design came back for one option." });

    const lost = result.current.mutateAsync(body);
    await listening();
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledTimes(2));
    act(() => send({ type: "plan.patch_failed", job_id: "j5", code: "lost", message: null, ...stored }));
    await expect(lost).rejects.toMatchObject({ code: "lost", message: "" });
  });

  it("an added option ends with its new card once its design arrives", async () => {
    const card = { option_id: "o9", name: "Warm homes grant" };
    const fetchMock = answers({
      "/tasks/t1/options": { status: 202, body: { job_id: "j2" } },
      "/tasks/t1/options/o9": { status: 200, body: card },
    });
    vi.stubGlobal("fetch", fetchMock);
    const queryClient = new QueryClient();
    const { result } = renderHook(() => useAddOption("t1"), { wrapper: streamWrapper(queryClient) });
    const added = result.current.mutateAsync({ text: "Warm homes grant" });
    await listening();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    act(() => {
      send({ type: "option.designed", job_id: "another-job", option_id: "o1", ...stored });
      send({ type: "option.designed", job_id: "j2", option_id: "o9", ...stored });
    });
    await expect(added).resolves.toEqual(card);
    expect(queryClient.getQueryData(["tasks", "t1", "options", "o9"])).toEqual(card);
  });

  it("an added option that could not be designed fails with the job's code", async () => {
    vi.stubGlobal("fetch", answers({ "/tasks/t1/options": { status: 202, body: { job_id: "j2" } } }));
    const queryClient = new QueryClient();
    const { result } = renderHook(() => useAddOption("t1"), { wrapper: streamWrapper(queryClient) });
    const added = result.current.mutateAsync({ text: "Warm homes grant" });
    await listening();
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledTimes(1));
    act(() => send({ type: "option.design_failed", job_id: "j2", code: "run_active", message: null, ...stored }));
    await expect(added).rejects.toMatchObject({ code: "run_active" });
  });

  it("a shortlist note refresh ends with its own job's frame and refreshes the longlist, or fails with the job's code", async () => {
    vi.stubGlobal("fetch", answers({ "/tasks/t1/shortlist/note": { status: 202, body: { job_id: "j7" } } }));
    const queryClient = new QueryClient();
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    const { result } = renderHook(() => useRefreshShortlistNote("t1"), { wrapper: streamWrapper(queryClient) });

    const refreshed = result.current.mutateAsync();
    await listening();
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledTimes(1));
    act(() => {
      send({ type: "shortlist.note_written", job_id: "another-job", written: true, ...stored });
      send({ type: "shortlist.note_written", job_id: "j7", written: false, ...stored });
    });
    await expect(refreshed).resolves.toBeUndefined();
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["tasks", "t1", "longlist"] });

    const failed = result.current.mutateAsync();
    await listening();
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledTimes(2));
    act(() => send({ type: "shortlist.note_failed", job_id: "j7", code: "lost", message: null, ...stored }));
    await expect(failed).rejects.toMatchObject({ code: "lost" });
  });

  describe("a theory of change upload", () => {
    const file = new File(["png"], "mine.png", { type: "image/png" });
    const turnBodies = async (fetchMock: ReturnType<typeof answers>) =>
      Promise.all(
        fetchMock.mock.calls
          .map(([input]) => input as Request)
          .filter((request) => request.url.endsWith("/task-agent-turns"))
          .map(async (request) => (await request.clone().json()) as { message: string }),
      );
    const upload = async (answered: boolean) => {
      const fetchMock = answers({
        "/toc/uploads": { status: 202, body: { job_id: "j3", upload_id: "u1" } },
        "/task-agent-turns": { status: 202, body: { job_id: "j4", client_turn_id: "c1" } },
      });
      vi.stubGlobal("fetch", fetchMock);
      const { result } = renderHook(() => useTocUpload("t1"), { wrapper: streamWrapper(new QueryClient()) });
      const done = result.current.mutateAsync({ file, note: "For councils" });
      await listening();
      await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      // Nothing more is sent until the read arrives.
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(fetchMock).toHaveBeenCalledTimes(1);
      act(() => {
        send({ type: "toc.upload_read", job_id: "another-job", upload_id: "u0", answered: false, counts: {}, ...stored });
        send({ type: "toc.upload_read", job_id: "j3", upload_id: "u1", answered, counts: { boxes: 6 }, ...stored });
      });
      await done;
      return turnBodies(fetchMock);
    };

    it("waits for its read, then sends the planner turn named for the local file", async () => {
      expect(await upload(false)).toEqual([expect.objectContaining({ message: uploadMessage("mine.png", "For councils") })]);
    });

    it("sends no planner turn when the read says the chat already has its answer", async () => {
      expect(await upload(true)).toEqual([]);
    });

    it("fails with the server's message when the file is not a theory of change", async () => {
      vi.stubGlobal("fetch", answers({ "/toc/uploads": { status: 202, body: { job_id: "j3", upload_id: "u1" } } }));
      const { result } = renderHook(() => useTocUpload("t1"), { wrapper: streamWrapper(new QueryClient()) });
      const done = result.current.mutateAsync({ file, note: "" });
      await listening();
      await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledTimes(1));
      act(() =>
        send({
          type: "toc.upload_failed",
          job_id: "j3",
          upload_id: "u1",
          code: "upload_not_theory",
          message: "That file does not look like a theory of change.",
          ...stored,
        }),
      );
      await expect(done).rejects.toMatchObject({ code: "upload_not_theory", message: "That file does not look like a theory of change." });
    });
  });

  describe("a missing-paper report", () => {
    const body = {
      kind: "missing_paper" as const,
      surface: "sources_tab" as const,
      task_id: "t1",
      raw_input: "10.1000/x",
    };
    const pending = { feedback_event_id: "e1", job_id: "j5", resolution: { failure_stage: null } };
    const report = () => {
      vi.stubGlobal(
        "fetch",
        answers({
          "/api/v1/feedback": { status: 201, body: pending },
          "/api/v1/feedback/e1": { status: 200, body: { feedback_event_id: "e1", job_id: null, resolution: { failure_stage: "cited" } } },
        }),
      );
      const hook = renderHook(() => useReportMissingPaper("t1"), { wrapper: streamWrapper(new QueryClient()) });
      const done = hook.result.current.mutateAsync(body);
      return { hook, done };
    };

    it("shows the pending record at once, then reads the answer when its lookup ends", async () => {
      const { hook, done } = report();
      await listening();
      await waitFor(() => expect(hook.result.current.stored).toMatchObject({ job_id: "j5" }));
      act(() => {
        send({ type: "feedback.paper_resolved", job_id: "another-job", feedback_event_id: "e0", ...stored });
        send({ type: "feedback.paper_resolved", job_id: "j5", feedback_event_id: "e1", ...stored });
      });
      await expect(done).resolves.toMatchObject({ resolution: { failure_stage: "cited" } });
    });

    it("fails, with the pending record kept, when its lookup fails", async () => {
      const { hook, done } = report();
      await listening();
      await waitFor(() => expect(hook.result.current.stored).toMatchObject({ job_id: "j5" }));
      act(() =>
        send({ type: "feedback.paper_failed", job_id: "j5", feedback_event_id: "e1", code: "lookup_failed", message: "Not now.", ...stored }),
      );
      await expect(done).rejects.toThrow("Not now.");
      expect(hook.result.current.stored).toMatchObject({ feedback_event_id: "e1" });
    });

    it("fails with the response's status and code when the server refuses it", async () => {
      vi.stubGlobal("fetch", answers({ "/api/v1/feedback": { status: 503, body: { error: { code: "busy", message: "Busy." } } } }));
      const hook = renderHook(() => useReportMissingPaper("t1"), { wrapper: streamWrapper(new QueryClient()) });
      await expect(hook.result.current.mutateAsync(body)).rejects.toMatchObject({ status: 503, code: "busy" });
    });

    it("fails as lost, with the pending record kept, when no word of its lookup comes", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const { hook, done } = report();
      const settled = done.catch((error: unknown) => error);
      await waitFor(() => expect(hook.result.current.stored).toMatchObject({ job_id: "j5" }));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(STREAM_RESULT_GIVE_UP_MS + 1);
      });
      expect(await settled).toMatchObject({ code: "lost" });
      expect(hook.result.current.stored).toMatchObject({ feedback_event_id: "e1" });
    });
  });
});
