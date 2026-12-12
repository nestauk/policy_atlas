import { createElement, type ReactNode } from "react";
import { focusManager, QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useTask, useTasks, useToc } from "../api/queries";
import { createQueryClient } from "../api/readPolicy";
import type { components } from "../api/gen/types";
import { AuthContext } from "../auth/AuthContext";
import type { AuthApi } from "../auth/types";
import { HIDDEN_STREAM_CLOSE_MS, setTaskStreamConnected, setUserStreamStatus } from "./streamPresence";
import { useUserStream } from "./userStream";

type UserRunStatusFrame = components["schemas"]["UserRunStatusFrame"];

const sseState = vi.hoisted(() => ({
  onFrame: null as null | ((frame: unknown) => void),
  onConnected: null as null | (() => void),
  opened: 0,
  closed: 0,
}));

vi.mock("../api/sse", () => ({
  connectEventStream: (options: { onFrame: (frame: unknown) => void; onConnected?: () => void }) => {
    sseState.onFrame = options.onFrame;
    sseState.onConnected = options.onConnected ?? null;
    sseState.opened += 1;
    return {
      close: () => {
        sseState.closed += 1;
      },
    };
  },
}));

function setVisibility(value: "hidden" | "visible") {
  Object.defineProperty(document, "visibilityState", { value, configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
}

const TASK_ID = "22222222-2222-2222-2222-222222222222";
const RUN_ID = "33333333-3333-3333-3333-333333333333";

const auth: AuthApi = {
  getAccessToken: async () => "token",
  signIn: () => undefined,
  signOut: () => undefined,
  onUnauthenticated: () => undefined,
  user: { sub: "user-1" },
  status: "authenticated",
};

function runningTask(status: UserRunStatusFrame["status"] = "running") {
  const run = { capability_run_id: RUN_ID, status, started_at: "2026-12-01T10:00:00Z", ended_at: null };
  return {
    task_id: TASK_ID,
    name: "Child care take-up",
    capability: "theory_of_change",
    latest_run: run,
    active_run: run,
    is_owner: true,
  };
}

/** Answers every read: the task, a list holding it, and a theory being checked. */
function stubFetch() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(input instanceof Request ? input.url : input.toString());
    let body: unknown = runningTask();
    if (url.pathname.endsWith("/api/v1/tasks")) {
      body = { data: [runningTask()], pagination: { page: 1, page_size: 200, total_items: 1, has_more: false } };
    } else if (url.pathname.endsWith("/toc")) {
      body = { task_id: TASK_ID, boxes: [], links: [], pathways: [], check_status: "checking" };
    }
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function wrapperFor(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return createElement(AuthContext.Provider, { value: auth }, createElement(QueryClientProvider, { client }, children));
  };
}

/** Mount the shell's timed reads: the task while it runs, and its theory while checked. */
function mountTaskTimers() {
  const fetchMock = stubFetch();
  renderHook(
    () => {
      useTask(TASK_ID, { pollWhileRunning: true });
      useToc(TASK_ID);
    },
    { wrapper: wrapperFor(createQueryClient()) },
  );
  return fetchMock;
}

beforeEach(() => {
  sseState.opened = 0;
  sseState.closed = 0;
  vi.useFakeTimers();
  vi.stubEnv("VITE_API_BASE_URL", "http://localhost:3000");
});

afterEach(() => {
  setVisibility("visible");
  setTaskStreamConnected(TASK_ID, false);
  setUserStreamStatus("off");
  focusManager.setFocused(undefined);
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.useRealTimers();
});

describe("timed reads", () => {
  it("send no request while the task's stream is connected, and resume when it drops", async () => {
    setTaskStreamConnected(TASK_ID, true);
    const fetchMock = mountTaskTimers();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    const firstReads = fetchMock.mock.calls.length;
    expect(firstReads).toBe(2);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5 * 60_000);
    });
    expect(fetchMock.mock.calls.length).toBe(firstReads);

    act(() => setTaskStreamConnected(TASK_ID, false));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(fetchMock.mock.calls.length).toBeGreaterThan(firstReads);
  });

  it("send no request from a hidden tab", async () => {
    const fetchMock = mountTaskTimers();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    const firstReads = fetchMock.mock.calls.length;
    act(() => focusManager.setFocused(false));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5 * 60_000);
    });
    expect(fetchMock.mock.calls.length).toBe(firstReads);
  });
});

describe("the user stream", () => {
  function mountList() {
    const fetchMock = stubFetch();
    const client = createQueryClient();
    renderHook(
      () => {
        useUserStream(true);
        useTasks({ scope: "mine" }, { background: true });
      },
      { wrapper: wrapperFor(client) },
    );
    return { client, fetchMock };
  }

  const frame = (status: UserRunStatusFrame["status"], taskId = TASK_ID): UserRunStatusFrame => ({
    type: "run.status",
    task_id: taskId,
    capability_run_id: taskId === TASK_ID ? RUN_ID : "44444444-4444-4444-4444-444444444444",
    capability: "theory_of_change",
    status,
    occurred_at: "2026-12-01T10:05:00Z",
  });

  it("replaces the list's timer while connected, and patches a run's status into the list", async () => {
    const { client, fetchMock } = mountList();
    await act(async () => {
      sseState.onConnected?.();
      await vi.advanceTimersByTimeAsync(100);
    });
    const firstReads = fetchMock.mock.calls.length;
    await act(async () => {
      sseState.onFrame?.(frame("running"));
      await vi.advanceTimersByTimeAsync(5 * 60_000);
    });
    // The connect's snapshot reads the list once; no timer reads it after.
    expect(fetchMock.mock.calls.length).toBe(firstReads + 1);

    await act(async () => {
      sseState.onFrame?.(frame("paused"));
    });
    const list = client.getQueryData<{ data: ReturnType<typeof runningTask>[] }>(["tasks", "list", { scope: "mine" }]);
    expect(list?.data[0].active_run?.status).toBe("paused");
    expect(fetchMock.mock.calls.length).toBe(firstReads + 1);
  });

  it("reads the list once for a task it does not hold", async () => {
    const { fetchMock } = mountList();
    await act(async () => {
      sseState.onConnected?.();
      await vi.advanceTimersByTimeAsync(100);
    });
    const firstReads = fetchMock.mock.calls.length;
    await act(async () => {
      sseState.onFrame?.(frame("succeeded", "55555555-5555-5555-5555-555555555555"));
      sseState.onFrame?.(frame("succeeded", "55555555-5555-5555-5555-555555555555"));
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(fetchMock.mock.calls.length).toBe(firstReads + 1);
  });

  it("sends no timed request from a hidden tab while refused, and reads the list once when the tab shows", async () => {
    const { fetchMock } = mountList();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    act(() => setUserStreamStatus("blocked"));
    act(() => focusManager.setFocused(false));
    const firstReads = fetchMock.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5 * 60_000);
    });
    expect(fetchMock.mock.calls.length).toBe(firstReads);
    await act(async () => {
      focusManager.setFocused(true);
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(fetchMock.mock.calls.length).toBe(firstReads + 1);
  });

  it("closes on a tab hidden for 5 minutes with no run in progress, and reopens when it shows", async () => {
    mountList();
    await act(async () => {
      sseState.onConnected?.();
      sseState.onFrame?.(frame("running"));
      sseState.onFrame?.(frame("succeeded"));
      await vi.advanceTimersByTimeAsync(100);
    });
    act(() => setVisibility("hidden"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(HIDDEN_STREAM_CLOSE_MS - 1);
    });
    expect(sseState.closed).toBe(0);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(sseState.closed).toBe(1);
    act(() => setVisibility("visible"));
    expect(sseState.opened).toBe(2);
  });

  it("stays open on a hidden tab while a run is in progress", async () => {
    mountList();
    await act(async () => {
      sseState.onConnected?.();
      sseState.onFrame?.(frame("running"));
    });
    act(() => setVisibility("hidden"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(HIDDEN_STREAM_CLOSE_MS * 2);
    });
    expect(sseState.closed).toBe(0);
  });

  it("falls back to a 60 s timer when the server refuses the stream", async () => {
    const { fetchMock } = mountList();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    act(() => setUserStreamStatus("blocked"));
    const firstReads = fetchMock.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(59_000);
    });
    expect(fetchMock.mock.calls.length).toBe(firstReads);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_000);
    });
    expect(fetchMock.mock.calls.length).toBe(firstReads + 1);
  });
});
