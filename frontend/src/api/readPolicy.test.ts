import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiError } from "../lib/errors";
import { createQueryClient, slowWhileFailing } from "./readPolicy";

function failingWith(status: number, retryAfter?: string) {
  const headers: Record<string, string> = retryAfter === undefined ? {} : { "Retry-After": retryAfter };
  const body = { error: { code: status === 503 ? "busy" : "refused", message: "No." } };
  return vi.fn(async () => {
    throw apiError(body, new Response(null, { status, headers }));
  });
}

describe("the read policy", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("does not try a 4xx read again", async () => {
    const client = createQueryClient();
    const read = failingWith(404);
    const settled = client.fetchQuery({ queryKey: ["projects", "x"], queryFn: read }).catch(() => "failed");
    await vi.advanceTimersByTimeAsync(60_000);
    expect(await settled).toBe("failed");
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("tries a 429 read again after its Retry-After", async () => {
    const client = createQueryClient();
    const read = failingWith(429, "300");
    const settled = client.fetchQuery({ queryKey: ["projects", "x"], queryFn: read }).catch(() => "failed");
    await vi.advanceTimersByTimeAsync(299_000);
    expect(read).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(read).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(300_000);
    expect(await settled).toBe("failed");
  });

  it("tries a busy 503 read again after its Retry-After, at most twice", async () => {
    const client = createQueryClient();
    const read = failingWith(503, "5");
    const settled = client.fetchQuery({ queryKey: ["projects", "x"], queryFn: read }).catch(() => "failed");
    await vi.advanceTimersByTimeAsync(4_999);
    expect(read).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(read).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(read).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(await settled).toBe("failed");
    expect(read).toHaveBeenCalledTimes(3);
  });

  it("tries a network failure again at most twice", async () => {
    const client = createQueryClient();
    const read = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const settled = client.fetchQuery({ queryKey: ["projects", "x"], queryFn: read }).catch(() => "failed");
    await vi.advanceTimersByTimeAsync(60_000);
    expect(await settled).toBe("failed");
    expect(read).toHaveBeenCalledTimes(3);
  });

  it("slows a timed read while it fails", async () => {
    const client = createQueryClient();
    const settled = client.fetchQuery({ queryKey: ["projects", "x"], queryFn: failingWith(500) }).catch(() => "failed");
    await vi.advanceTimersByTimeAsync(60_000);
    await settled;
    const query = client.getQueryCache().find({ queryKey: ["projects", "x"] })!;
    expect(slowWhileFailing(15_000, query)).toBeGreaterThan(15_000);
    expect(slowWhileFailing(15_000, { state: { ...query.state, fetchFailureCount: 0 } })).toBe(15_000);
  });

  it("does not read a task's stream-fed data again on focus or mount", () => {
    const client = createQueryClient();
    const defaults = client.getQueryDefaults(["tasks", "t1", "evidence"]);
    expect(defaults.staleTime).toBe(Infinity);
    expect(defaults.refetchOnWindowFocus).toBe(false);
  });
});
