import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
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
    expect(screen.getByRole("link", { name: "What's new" })).toHaveAttribute("href", "/whats-new");
    expect(screen.getByRole("link", { name: "FAQ" })).toHaveAttribute("href", "/faq");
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
    expect(within(footer).getByRole("link", { name: /^Substack\s*\(opens in new tab\)$/ })).toHaveAttribute("target", "_blank");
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

describe("SplashView Request access", () => {
  const INVITE_LINE = "You are using an invite link.";

  afterEach(() => {
    vi.restoreAllMocks();
    window.history.replaceState(null, "", "/");
  });

  function renderSplash() {
    return render(
      <MemoryRouter>
        <SplashView />
      </MemoryRouter>,
    );
  }

  async function sendRequest(): Promise<Record<string, unknown>> {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ entry_id: "1", email: "ada@example.com", created_at: "x" }), {
        status: 201,
      }),
    );
    const user = userEvent.setup();
    await user.type(screen.getByLabelText(/^email$/i), "ada@dhsc.example");
    await user.type(screen.getByLabelText(/^name$/i), "Ada");
    await user.type(screen.getByLabelText(/what would you like to use policy atlas for/i), "Research");
    await user.click(screen.getByRole("button", { name: /^submit$/i }));
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    return JSON.parse(fetchSpy.mock.calls[0][1]?.body as string) as Record<string, unknown>;
  }

  it("shows the intro and, once sent, the same success message to everyone", async () => {
    renderSplash();

    expect(
      screen.getByText(
        "Tell us a little about yourself. If your organisation already has access, we email " +
          "your sign-in details in a few minutes. If not, we review your request and get in touch.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(INVITE_LINE)).not.toBeInTheDocument();

    const body = await sendRequest();

    expect(body).not.toHaveProperty("invite_code");
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Thanks. Check your email in a few minutes. If nothing arrives, we are reviewing your " +
        "request and will get in touch. If you already have an account, use sign in.",
    );
  });

  it("with an invite link, says so, sends the code and clears it from the address", async () => {
    const scrollIntoView = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
    // As pasted in a chat: lower case, with the sentence's full stop.
    window.history.replaceState(null, "", "/#invite=k7q2-m9xd-3fhp.");
    renderSplash();

    expect(screen.getByText(INVITE_LINE)).toBeInTheDocument();
    expect(window.location.hash).toBe("#access");
    expect(scrollIntoView).toHaveBeenCalled();

    const body = await sendRequest();

    expect(body.invite_code).toBe("K7Q2M9XD3FHP");
  });

  it("treats an address whose fragment is not a code as having none, and still clears it", async () => {
    window.history.replaceState(null, "", `/#invite=${"A".repeat(80)}`);
    renderSplash();

    expect(screen.queryByText(INVITE_LINE)).not.toBeInTheDocument();
    expect(window.location.hash).toBe("#access");

    const body = await sendRequest();

    expect(body).not.toHaveProperty("invite_code");
  });

  it("once sent, focuses the success message, whose Sign in starts the sign-in", async () => {
    renderSplash();
    await sendRequest();
    const success = await screen.findByRole("status");
    expect(success).toHaveFocus();
    await userEvent.setup().click(within(success).getByRole("button", { name: "sign in" }));
    expect(await screen.findByText(/paste a dev-issuer token/i)).toBeInTheDocument();
  });
});
