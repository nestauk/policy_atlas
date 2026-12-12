import { afterEach, describe, expect, it, vi } from "vitest";

import { watchFrames } from "../api/frameBus";
import { setPlanEdits } from "../store/planEdits";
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

  it("does not reload while a task holds unsaved plan edits", () => {
    vi.stubEnv("VITE_RELEASE", "41");
    noteServerRelease("42");
    setPlanEdits("task-1", { question: "A sharper question" });
    const reload = vi.fn();
    expect(reloadIfNewerRelease(reload)).toBe(false);
    setPlanEdits("task-1", {});
    expect(reloadIfNewerRelease(reload)).toBe(true);
  });

  it("does not reload while a request waits for its result on the stream", () => {
    vi.stubEnv("VITE_RELEASE", "41");
    noteServerRelease("42");
    const watch = watchFrames(() => () => {});
    const reload = vi.fn();
    expect(reloadIfNewerRelease(reload)).toBe(false);
    watch.stop();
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
