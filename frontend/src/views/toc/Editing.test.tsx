import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { SseFrame } from "../../api/sseFrame";
import { TOC_REVIEW_NOT_FINISHED } from "../../lib/errors";
import { RunStreamProvider } from "../../store/useRunStream";
import { useTocEditor } from "./Editing";

interface StreamCallbacks {
  onFrame: (frame: SseFrame) => void;
  onReplayDone?: () => void;
  onConnected?: () => void;
  onError?: (error: unknown) => void;
}

const sse = vi.hoisted(() => ({ options: null as null | StreamCallbacks }));

vi.mock("../../api/sse", () => ({
  connectEventStream: (options: StreamCallbacks) => {
    sse.options = options;
    return { close: () => undefined };
  },
}));
vi.mock("../../auth", () => ({ useAuth: () => ({ getAccessToken: async () => "token", onUnauthenticated: vi.fn() }) }));
vi.mock("../../api/mutations", () => ({ useTocEdit: () => ({ mutate: vi.fn(), isPending: false }) }));
vi.mock("../../api/queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api/queries")>()),
  useTocHistory: () => ({ data: [] }),
}));

const TASK_ID = "11111111-1111-1111-1111-111111111111";

const reviewEnded = (code: string | null, sequence: number) =>
  ({ type: "toc.review_changed", reviewing: false, code, message: null, occurred_at: "2026-12-01T10:00:00Z", sequence }) as SseFrame;

function mountEditor() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderHook(() => useTocEditor(TASK_ID, true), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>
        <RunStreamProvider taskId={TASK_ID}>{children}</RunStreamProvider>
      </QueryClientProvider>
    ),
  });
}

describe("useTocEditor and the review's end", () => {
  beforeEach(() => {
    sse.options = null;
  });

  it("says nothing on opening a task whose history holds a failed review and a later good one", () => {
    const { result } = mountEditor();
    act(() => {
      sse.options?.onConnected?.();
      sse.options?.onFrame(reviewEnded("lost", 3));
      sse.options?.onFrame(reviewEnded(null, 5));
      sse.options?.onReplayDone?.();
    });
    expect(result.current.error).toBeNull();
  });

  it("says the review did not finish when it fails now, live or while the connection was down", () => {
    const { result } = mountEditor();
    act(() => {
      sse.options?.onConnected?.();
      sse.options?.onReplayDone?.();
      sse.options?.onFrame(reviewEnded("lost", 3));
    });
    expect(result.current.error).toBe(TOC_REVIEW_NOT_FINISHED);

    const again = mountEditor();
    act(() => {
      sse.options?.onConnected?.();
      sse.options?.onReplayDone?.();
      sse.options?.onError?.(new Error("dropped"));
      sse.options?.onConnected?.();
      sse.options?.onFrame(reviewEnded("lost", 4));
      sse.options?.onReplayDone?.();
    });
    expect(again.result.current.error).toBe(TOC_REVIEW_NOT_FINISHED);
  });
});
