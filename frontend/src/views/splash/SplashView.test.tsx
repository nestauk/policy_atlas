import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SplashView } from "./SplashView";

vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: null,
    status: "unauthenticated",
    signIn: vi.fn(),
    signOut: vi.fn(),
    onUnauthenticated: vi.fn(),
    getAccessToken: async () => null,
  }),
}));

vi.mock("../../auth/DevTokenAuthProvider", () => ({
  acceptDevToken: vi.fn(),
}));

describe("SplashView", () => {
  it("renders the hero and Request access / Sign in CTAs", () => {
    render(
      <MemoryRouter>
        <SplashView />
      </MemoryRouter>,
    );
    expect(
      screen.getByRole("heading", { name: /create policy plans you can trust/i }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /request access/i }).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /sign in/i })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /^request access$/i })).toBeInTheDocument();
    // Feature steps stay hidden until screenshots are ready.
    expect(screen.queryByText(/quickly become an expert/i)).not.toBeInTheDocument();
  });

  it("has a banner, one main region and a footer; links that leave say they open a new tab", () => {
    render(
      <MemoryRouter>
        <SplashView />
      </MemoryRouter>,
    );
    expect(screen.getByRole("banner")).toBeInTheDocument();
    const main = screen.getByRole("main");
    expect(within(main).getByRole("heading", { level: 1 })).toBeInTheDocument();
    expect(within(main).getByRole("heading", { name: /^request access$/i })).toBeInTheDocument();
    // The app's own footer, with the two Policy Atlas links.
    const footer = screen.getByRole("contentinfo");
    expect(within(footer).getByRole("link", { name: /^Policy Atlas project page\s*\(opens in new tab\)$/ })).toHaveAttribute("target", "_blank");
    expect(within(footer).getByRole("link", { name: /^Policy Atlas Substack\s*\(opens in new tab\)$/ })).toHaveAttribute("target", "_blank");
    expect(within(footer).getByRole("link", { name: "Privacy policy" })).toHaveAttribute("href", "/privacy");
  });

  describe("the fold animation", () => {
    afterEach(() => {
      vi.restoreAllMocks();
    });

    /** Frame requests held back, so the test says when a frame runs. */
    const holdFrames = () => {
      const pending = new Map<number, FrameRequestCallback>();
      let nextId = 1;
      vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
        pending.set(nextId, callback);
        return nextId++;
      });
      vi.spyOn(window, "cancelAnimationFrame").mockImplementation((id) => {
        pending.delete(id);
      });
      const runFramesAt = (now: number) => {
        const due = [...pending.values()];
        pending.clear();
        act(() => due.forEach((callback) => callback(now)));
      };
      return { pending, runFramesAt };
    };

    it("runs until the reader stops it, and plays again on request", () => {
      const { pending, runFramesAt } = holdFrames();
      const start = performance.now();
      render(
        <MemoryRouter>
          <SplashView />
        </MemoryRouter>,
      );

      // The header mark and the field behind the hero each run a loop.
      expect(pending.size).toBe(2);
      runFramesAt(start + 6000);
      expect(pending.size).toBe(2);

      fireEvent.click(screen.getByRole("button", { name: "Stop animation" }));
      // The field draws its resting frame once, then nothing asks for a frame.
      runFramesAt(start + 7000);
      expect(pending.size).toBe(0);

      fireEvent.click(screen.getByRole("button", { name: "Play animation" }));
      expect(pending.size).toBe(2);
    });

    it("starts stopped for a reader who asked for reduced motion", () => {
      vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
      const { pending, runFramesAt } = holdFrames();
      render(
        <MemoryRouter>
          <SplashView />
        </MemoryRouter>,
      );

      runFramesAt(performance.now());
      expect(pending.size).toBe(0);
      expect(screen.getByRole("button", { name: "Play animation" })).toBeInTheDocument();
      vi.unstubAllGlobals();
    });
  });
});
