import { createElement, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "../auth/AuthContext";
import type { AuthApi } from "../auth/types";
import {
  TaskAgentStreamInterruptedError,
  consumeTaskAgentStream,
  taskNameFromQuestion,
  useArchiveProject,
  useCreateTask,
  useUpdateProject,
  useUpdateTask,
} from "./mutations";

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

// Task 033 phase 10a: cross-family cache invalidation — a project-family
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

describe("cross-family cache invalidation (task 033 phase 10a)", () => {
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

  it("useArchiveProject posts the archive route and refreshes the projects (round 11)", async () => {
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
    // Round 14: its solo tasks were archived with it.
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

// Task 044 (C10): the project assignment is no longer a follow-on PATCH — it
// travels in the create body and is written in the same transaction. What
// these tests pin is unchanged in substance: a refused assignment is
// surfaced rather than silently leaving a task behind, and the opening turn
// never fires after a refusal. The refusal now comes back on the create
// itself, which is the point — there is no half-created state left to
// describe.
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
    // Task 058 (N9): the Agent tab streams the opening turn; create never posts it.
    const calledUrls = fetchMock.mock.calls.map(([req]) => (req as Request).url);
    expect(calledUrls.some((url) => url.includes("/task-agent-turns"))).toBe(false);
  });
});

describe("consumeTaskAgentStream (task 058, N9)", () => {
  function body(lines: string[], splitAt?: number): ReadableStream<Uint8Array> {
    const text = lines.map((line) => `${line}\n`).join("");
    const encoder = new TextEncoder();
    const pieces = splitAt === undefined ? [text] : [text.slice(0, splitAt), text.slice(splitAt)];
    return new ReadableStream({
      start(controller) {
        for (const piece of pieces) controller.enqueue(encoder.encode(piece));
        controller.close();
      },
    });
  }

  it("hands over progress and deltas in order, then returns the one terminal event", async () => {
    const events: string[] = [];
    const terminal = await consumeTaskAgentStream(
      body(
        [
          JSON.stringify({ type: "progress", label: "Drafting the plan" }),
          JSON.stringify({ type: "delta", text: "I can " }),
          JSON.stringify({ type: "delta", text: "search for this." }),
          JSON.stringify({ type: "completed", turn: { reply: "I can search for this." } }),
          JSON.stringify({ type: "delta", text: "ignored after the terminal event" }),
        ],
        23,
      ),
      (event) => events.push(event.type === "delta" ? event.text : event.type),
    );
    expect(events).toEqual(["progress", "I can ", "search for this.", "completed"]);
    expect(terminal).toMatchObject({ type: "completed", turn: { reply: "I can search for this." } });
  });

  it("says the connection dropped when the body ends before a terminal event", async () => {
    await expect(
      consumeTaskAgentStream(body([JSON.stringify({ type: "delta", text: "half" })]), () => undefined),
    ).rejects.toBeInstanceOf(TaskAgentStreamInterruptedError);
  });
});
