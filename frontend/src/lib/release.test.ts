import { afterEach, describe, expect, it, vi } from "vitest";

import { noteServerRelease, reloadIfNewerRelease, resetSeenRelease } from "./release";

afterEach(() => {
  resetSeenRelease();
  vi.unstubAllEnvs();
  document.body.innerHTML = "";
});

describe("a newer release", () => {
  it("reloads the tab at a safe moment", () => {
    vi.stubEnv("VITE_RELEASE", "41");
    const reload = vi.fn();
    noteServerRelease("41");
    expect(reloadIfNewerRelease(reload)).toBe(false);
    noteServerRelease("42");
    expect(reloadIfNewerRelease(reload)).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("does not reload while a field holds unsent text", () => {
    vi.stubEnv("VITE_RELEASE", "41");
    noteServerRelease("42");
    document.body.innerHTML = "<textarea>Half a question</textarea>";
    const reload = vi.fn();
    expect(reloadIfNewerRelease(reload)).toBe(false);
    document.querySelector("textarea")!.value = "";
    expect(reloadIfNewerRelease(reload)).toBe(true);
  });

  it("does nothing when either release is missing or 0", () => {
    const reload = vi.fn();
    noteServerRelease("42");
    expect(reloadIfNewerRelease(reload)).toBe(false);
    vi.stubEnv("VITE_RELEASE", "41");
    resetSeenRelease();
    noteServerRelease(null);
    expect(reloadIfNewerRelease(reload)).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });
});
