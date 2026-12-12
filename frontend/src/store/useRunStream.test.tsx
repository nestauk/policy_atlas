import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, render, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useTaskFrames } from "../api/frameBus";
import { createQueryClient } from "../api/readPolicy";
import type { SseFrame } from "../api/sseFrame";
import {
  HIDDEN_STREAM_CLOSE_MS,
  INGEST_REFRESH_THROTTLE_MS,
  RUN_STREAM_INVALIDATE_DEBOUNCE_MS,
  RunStreamProvider,
  useRunStream,
} from "./useRunStream";

interface StreamCallbacks {
  cursor?: number;
  onCursor?: (cursor: number) => void;
  onFrame: (frame: SseFrame) => void;
  onReplayDone?: () => void;
  onAccessEnded?: () => void;
  onConnected?: () => void;
  onStreamLimit?: () => void;
  onError?: (error: unknown) => void;
}

const sseState = vi.hoisted(() => ({
  onFrame: null as null | ((frame: SseFrame) => void),
  options: null as null | StreamCallbacks,
  connects: [] as StreamCallbacks[],
  close: vi.fn(),
}));

vi.mock("../api/sse", () => ({
  connectEventStream: (options: StreamCallbacks) => {
    sseState.onFrame = options.onFrame;
    sseState.options = options;
    sseState.connects.push(options);
    return { close: sseState.close };
  },
}));

const authApi = vi.hoisted(() => ({
  getAccessToken: async () => "token",
  onUnauthenticated: vi.fn(),
}));

vi.mock("../auth", () => ({
  useAuth: () => authApi,
}));

const TASK_ID = "11111111-1111-1111-1111-111111111111";

describe("RunStreamProvider / useRunStream", () => {
  beforeEach(() => {
    sseState.onFrame = null;
    sseState.connects = [];
    sseState.close.mockClear();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("shares one connection's state with consumers", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result } = renderHook(() => useRunStream(TASK_ID), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
          <RunStreamProvider taskId={TASK_ID}>{children}</RunStreamProvider>
        </QueryClientProvider>
      ),
    });
    expect(result.current.connectionStatus).toBe("connecting");
    expect(sseState.onFrame).not.toBeNull();
  });

  function mountWithSpy() {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateQueries = vi.spyOn(client, "invalidateQueries").mockResolvedValue(undefined);
    renderHook(() => useRunStream(TASK_ID), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
          <RunStreamProvider taskId={TASK_ID}>{children}</RunStreamProvider>
        </QueryClientProvider>
      ),
    });
    const invalidatedKeys = () =>
      invalidateQueries.mock.calls.map((call) => (call[0] as { queryKey: unknown[] }).queryKey);
    return { invalidateQueries, invalidatedKeys };
  }

  const status = (id: string, value: "running" | "succeeded", sequence: number): SseFrame => ({
    type: "run.status",
    capability_run_id: id,
    status: value,
    occurred_at: "2026-07-21T10:00:00Z",
    sequence,
  });

  const tick = (stage: "ingest" | "synthesise"): SseFrame => ({
    type: "tick",
    activity: "Reading full texts",
    capability_run_id: null,
    stage,
    done: null,
    total: null,
    unit: null,
    section: null,
    heartbeat: false,
    occurred_at: "2026-07-21T10:00:00Z",
    ephemeral: true,
  });

  const key = (...rest: string[]) => ["tasks", TASK_ID, ...rest];
  const sorted = (keys: unknown[][]) => keys.map((entry) => JSON.stringify(entry)).sort();

  it("hands each new frame once to the requests waiting on the stream, never a replay", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result } = renderHook(() => useTaskFrames(), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
          <RunStreamProvider taskId={TASK_ID}>{children}</RunStreamProvider>
        </QueryClientProvider>
      ),
    });
    const seen: string[] = [];
    const stop = result.current((frame) => seen.push(frame.type));
    const completed: SseFrame = {
      type: "agent_turn.completed",
      client_turn_id: "c1",
      turn_index: 2,
      turn: { reply: "Done." } as Extract<SseFrame, { type: "agent_turn.completed" }>["turn"],
      occurred_at: "2026-07-21T10:00:00Z",
      sequence: 4,
    };
    act(() => {
      sseState.onFrame?.({ type: "agent_turn.delta", ephemeral: true, client_turn_id: "c1", label: null, text: "Do" });
      sseState.onFrame?.(completed);
      sseState.onFrame?.(completed);
    });
    stop();
    act(() => sseState.onFrame?.(status("walk", "running", 5)));
    expect(seen).toEqual(["agent_turn.delta", "agent_turn.completed"]);
  });

  it("hands no frame of the first connection's backlog to the waiting requests, but a reconnect's backlog it does", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result } = renderHook(() => useTaskFrames(), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
          <RunStreamProvider taskId={TASK_ID}>{children}</RunStreamProvider>
        </QueryClientProvider>
      ),
    });
    const seen: number[] = [];
    result.current((frame) => {
      if ("sequence" in frame) seen.push(frame.sequence);
    });
    const failed = (sequence: number) =>
      ({
        type: "agent_turn.failed",
        client_turn_id: "c1",
        turn_index: 2,
        code: "model_failed",
        message: null,
        occurred_at: "2026-07-21T10:00:00Z",
        sequence,
      }) as unknown as SseFrame;
    act(() => {
      sseState.options?.onConnected?.();
      // An earlier attempt's failure, stored before this page opened: a
      // Retry pressed now reuses the turn's id and must not end with it.
      sseState.onFrame?.(failed(3));
      sseState.options?.onReplayDone?.();
      sseState.onFrame?.(failed(4));
    });
    expect(seen).toEqual([4]);
    act(() => {
      sseState.options?.onError?.(new Error("dropped"));
      sseState.options?.onConnected?.();
      // What landed while the connection was down: a result a request waits on.
      sseState.onFrame?.(failed(5));
      sseState.options?.onReplayDone?.();
    });
    expect(seen).toEqual([4, 5]);
  });

  it("hands a job's end and a turn's completion in the first connection's backlog to the requests waiting on them", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result } = renderHook(() => useTaskFrames(), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
          <RunStreamProvider taskId={TASK_ID}>{children}</RunStreamProvider>
        </QueryClientProvider>
      ),
    });
    const seen: string[] = [];
    result.current((frame) => seen.push(frame.type));
    act(() => {
      // The stream was refused at first; the option was added meanwhile and
      // its design stored before the stream connected.
      sseState.options?.onConnected?.();
      sseState.onFrame?.({
        type: "option.designed",
        job_id: "j1",
        occurred_at: "2026-07-21T10:00:00Z",
        sequence: 3,
      } as unknown as SseFrame);
      // A turn sent before the stream connected, which finished meanwhile.
      sseState.onFrame?.({
        type: "agent_turn.completed",
        client_turn_id: "c2",
        turn_index: 3,
        turn: { reply: "Done." },
        occurred_at: "2026-07-21T10:00:00Z",
        sequence: 4,
      } as unknown as SseFrame);
      sseState.options?.onReplayDone?.();
    });
    expect(seen).toEqual(["option.designed", "agent_turn.completed"]);
  });

  it("a Theory of change review's frames refresh the graph, and its end the suggestions too", async () => {
    const { invalidatedKeys } = mountWithSpy();
    const review = (reviewing: boolean, sequence: number): SseFrame => ({
      type: "toc.review_changed",
      reviewing,
      code: null,
      message: null,
      occurred_at: "2026-07-21T10:00:00Z",
      sequence,
    });
    act(() => sseState.onFrame?.(review(true, 1)));
    await act(async () => {
      vi.advanceTimersByTime(RUN_STREAM_INVALIDATE_DEBOUNCE_MS);
    });
    expect(sorted(invalidatedKeys())).toEqual(sorted([key("toc")]));
    act(() => sseState.onFrame?.(review(false, 2)));
    await act(async () => {
      vi.advanceTimersByTime(RUN_STREAM_INVALIDATE_DEBOUNCE_MS);
    });
    expect(sorted(invalidatedKeys())).toEqual(sorted([key("toc"), key("toc"), key("toc", "proposals"), key("toc", "history")]));
  });

  it("a stage frame refreshes only what its stage changes, once per window", async () => {
    const { invalidateQueries, invalidatedKeys } = mountWithSpy();
    act(() => {
      sseState.onFrame?.(status("walk", "running", 1));
      sseState.onFrame?.({
        type: "stage.completed", capability_run_id: "walk",
        stage: "acquire", label: "Searching", summary: {}, seconds: 3,
        occurred_at: "2026-07-21T10:00:03Z", sequence: 2,
      });
    });
    expect(invalidateQueries).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(RUN_STREAM_INVALIDATE_DEBOUNCE_MS);
    });
    expect(sorted(invalidatedKeys())).toEqual(
      sorted([
        key("detail"), key("runs"), key("decisions"), key("check-ins"),
        key("funnel"), key("landscape"), key("evidence"), key("coverage"), key("source-dossier"),
      ]),
    );
  });

  it("a child walk's frames refresh the options queries and the longlist only", async () => {
    const { invalidatedKeys } = mountWithSpy();
    act(() => sseState.onFrame?.(status("walk", "running", 1)));
    await act(async () => {
      vi.advanceTimersByTime(RUN_STREAM_INVALIDATE_DEBOUNCE_MS);
    });
    const before = invalidatedKeys().length;

    act(() => {
      sseState.onFrame?.(status("child", "running", 2));
      sseState.onFrame?.({
        type: "stage.completed", capability_run_id: "child",
        stage: "acquire", label: "Searching", summary: { found: 12 }, seconds: 4,
        occurred_at: "2026-07-21T10:00:04Z", sequence: 3,
      });
      sseState.onFrame?.(status("child", "succeeded", 4));
    });
    await act(async () => {
      vi.advanceTimersByTime(RUN_STREAM_INVALIDATE_DEBOUNCE_MS);
    });
    expect(sorted(invalidatedKeys().slice(before))).toEqual(sorted([key("longlist"), key("options")]));
  });

  it("opening a task reads each query once; a reconnect's backlog reads what it touched once", async () => {
    vi.useFakeTimers();
    const client = createQueryClient();
    const reads = vi.fn(async () => ({ rows: [] }));
    function Sources() {
      useQuery({ queryKey: key("evidence"), queryFn: reads });
      return null;
    }
    render(
      <QueryClientProvider client={client}>
        <RunStreamProvider taskId={TASK_ID}>
          <Sources />
        </RunStreamProvider>
      </QueryClientProvider>,
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(reads).toHaveBeenCalledTimes(1);

    const acquired = (sequence: number): SseFrame => ({
      type: "stage.completed", capability_run_id: "walk",
      stage: "acquire", label: "Searching", summary: {}, seconds: 3,
      occurred_at: "2026-07-21T10:00:03Z", sequence,
    });
    // The first connection's backlog: its history, then the end comment.
    await act(async () => {
      sseState.options?.onConnected?.();
      sseState.onFrame?.(status("walk", "running", 1));
      sseState.onFrame?.(acquired(2));
      sseState.options?.onReplayDone?.();
      await vi.advanceTimersByTimeAsync(5_000);
    });
    expect(reads).toHaveBeenCalledTimes(1);

    // A reconnect later: what was missed is read again, once.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
      sseState.options?.onConnected?.();
      sseState.onFrame?.(acquired(3));
      sseState.onFrame?.(acquired(4));
      sseState.options?.onReplayDone?.();
      await vi.advanceTimersByTimeAsync(5_000);
    });
    expect(reads).toHaveBeenCalledTimes(2);
  });

  it("ingest ticks refresh the sources list and the landscape once per 5 s window (task 058, N16)", async () => {
    const { invalidatedKeys } = mountWithSpy();
    act(() => {
      sseState.onFrame?.(tick("ingest"));
      sseState.onFrame?.(tick("ingest"));
    });
    await act(async () => {
      vi.advanceTimersByTime(INGEST_REFRESH_THROTTLE_MS - 1);
    });
    act(() => sseState.onFrame?.(tick("ingest")));
    expect(invalidatedKeys()).toEqual([]);
    await act(async () => {
      vi.advanceTimersByTime(1);
    });
    expect(invalidatedKeys()).toEqual([
      ["tasks", TASK_ID, "evidence"],
      ["tasks", TASK_ID, "landscape"],
      ["tasks", TASK_ID, "funnel"],
    ]);

    // A tick after the window closes opens the next one.
    act(() => sseState.onFrame?.(tick("ingest")));
    await act(async () => {
      vi.advanceTimersByTime(INGEST_REFRESH_THROTTLE_MS);
    });
    expect(invalidatedKeys()).toHaveLength(6);
  });

  it("task.updated frames (a rename) refresh the task and the task lists once", async () => {
    const { invalidatedKeys } = mountWithSpy();
    const renamed = (name: string, sequence: number): SseFrame => ({
      type: "task.updated", name, question: null, status: null,
      occurred_at: "2026-07-21T10:00:00Z", sequence,
    } as SseFrame);
    act(() => {
      sseState.onFrame?.(renamed("Old", 1));
      sseState.onFrame?.(renamed("New", 2));
    });
    await act(async () => {
      vi.advanceTimersByTime(RUN_STREAM_INVALIDATE_DEBOUNCE_MS);
    });
    expect(invalidatedKeys()).toEqual([["tasks", TASK_ID, "detail"], ["tasks", "list"]]);
  });

  it("a tick of a stage that writes only at its end refreshes nothing", async () => {
    const { invalidateQueries } = mountWithSpy();
    act(() => sseState.onFrame?.(tick("synthesise")));
    await act(async () => {
      vi.advanceTimersByTime(INGEST_REFRESH_THROTTLE_MS * 2);
    });
    expect(invalidateQueries).not.toHaveBeenCalled();
  });

  it("marks the backlog done when the server says so", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result } = renderHook(() => useRunStream(TASK_ID), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
          <RunStreamProvider taskId={TASK_ID}>{children}</RunStreamProvider>
        </QueryClientProvider>
      ),
    });
    expect(result.current.backlogDone).toBe(false);
    act(() => sseState.options?.onReplayDone?.());
    expect(result.current.backlogDone).toBe(true);
  });

  it("when access ends, reads the task again so the page shows what a reload would", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateQueries = vi.spyOn(client, "invalidateQueries").mockResolvedValue(undefined);
    renderHook(() => useRunStream(TASK_ID), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
          <RunStreamProvider taskId={TASK_ID}>{children}</RunStreamProvider>
        </QueryClientProvider>
      ),
    });
    act(() => sseState.options?.onAccessEnded?.());
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ["tasks", TASK_ID, "detail"] });
  });

  it("over the stream limit, says nothing and reads on its timers, not reconnecting", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result } = renderHook(() => useRunStream(TASK_ID), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
          <RunStreamProvider taskId={TASK_ID}>{children}</RunStreamProvider>
        </QueryClientProvider>
      ),
    });
    act(() => {
      sseState.options?.onStreamLimit?.();
      sseState.options?.onError?.(new Error("SSE connect failed with status 429"));
    });
    expect(result.current.connectionStatus).toBe("connecting");
    act(() => sseState.options?.onError?.(new Error("network")));
    expect(result.current.connectionStatus).toBe("connecting");
    act(() => {
      sseState.options?.onConnected?.();
      sseState.options?.onError?.(new Error("network"));
    });
    expect(result.current.connectionStatus).toBe("reconnecting");
  });

  describe("in a hidden tab", () => {
    function setVisibility(value: "hidden" | "visible") {
      Object.defineProperty(document, "visibilityState", { value, configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    }
    afterEach(() => setVisibility("visible"));

    function mountConnected() {
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      vi.spyOn(client, "invalidateQueries").mockResolvedValue(undefined);
      renderHook(() => useRunStream(TASK_ID), {
        wrapper: ({ children }: { children: ReactNode }) => (
          <QueryClientProvider client={client}>
            <RunStreamProvider taskId={TASK_ID}>{children}</RunStreamProvider>
          </QueryClientProvider>
        ),
      });
      act(() => {
        sseState.options?.onConnected?.();
        sseState.onFrame?.(status("walk", "running", 1));
        sseState.onFrame?.(status("walk", "succeeded", 2));
        sseState.options?.onCursor?.(2);
      });
    }

    it("closes the stream after 5 minutes with no run in progress, and reopens at its place", () => {
      mountConnected();
      act(() => setVisibility("hidden"));
      act(() => {
        vi.advanceTimersByTime(HIDDEN_STREAM_CLOSE_MS - 1);
      });
      expect(sseState.close).not.toHaveBeenCalled();
      act(() => {
        vi.advanceTimersByTime(1);
      });
      expect(sseState.close).toHaveBeenCalledTimes(1);

      act(() => setVisibility("visible"));
      expect(sseState.connects).toHaveLength(2);
      expect(sseState.connects[1].cursor).toBe(2);
    });

    it("keeps the stream while a run is in progress", () => {
      mountConnected();
      act(() => sseState.onFrame?.(status("walk-2", "running", 3)));
      act(() => setVisibility("hidden"));
      act(() => {
        vi.advanceTimersByTime(HIDDEN_STREAM_CLOSE_MS * 2);
      });
      expect(sseState.close).not.toHaveBeenCalled();
    });
  });

  it("throws when used outside the provider", () => {
    expect(() => renderHook(() => useRunStream(TASK_ID))).toThrow(/RunStreamProvider/);
  });

  it("closes the connection on unmount", () => {
    const { unmount } = render(
      <QueryClientProvider client={new QueryClient()}>
        <RunStreamProvider taskId={TASK_ID}>
          <div />
        </RunStreamProvider>
      </QueryClientProvider>,
    );
    expect(sseState.onFrame).not.toBeNull();
    unmount();
    expect(sseState.close).toHaveBeenCalled();
  });
});
