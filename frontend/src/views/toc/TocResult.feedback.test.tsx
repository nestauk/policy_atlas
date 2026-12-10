/**
 * The use-intent question on a theory of change (in-app feedback, element C):
 * when the page mounts it, what opens it, and what keeps it closed. The
 * dialog itself is tested in `feedback/UseIntentPrompt.test.tsx`.
 */
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as queries from "../../api/queries";
import { ToastProvider } from "../../ui/radix/Toast";
import { TooltipProvider } from "../../ui/radix/Tooltip";
import { TOC_INTENT } from "../feedback/questions";
import { TASK_ID, tocEvidenceFixture, tocGraphFixture } from "./fixture";
import { TocResult } from "./TocResult";
import type { TocGraph } from "./types";

const state = vi.hoisted(() => ({
  on: true,
  publicView: false,
  submit: vi.fn(),
}));
vi.mock("../../lib/feedback", () => ({ feedbackEnabled: (element: string) => state.on && element === "use_intent_toc" }));
vi.mock("../publicView", () => ({ usePublicView: () => state.publicView }));
vi.mock("../../api/feedback", () => ({
  useFeedback: () => ({ data: [] }),
  useSubmitFeedback: () => ({
    // As the real hook: `onSuccess` runs when the save succeeded.
    mutate: (body: unknown, options?: { onSuccess?: () => void }) => {
      state.submit(body);
      options?.onSuccess?.();
    },
    isPending: false,
    isSuccess: true,
    isError: false,
  }),
}));
vi.mock("../../auth", () => ({ useAuth: () => ({ user: { sub: "ada" } }) }));
vi.mock("../../api/queries", () => ({
  useTask: vi.fn(() => ({ data: { name: "Ads and obesity" } })),
  useToc: vi.fn(),
  useTocEvidence: vi.fn(() => ({ data: tocEvidenceFixture() })),
  useTocDocumentContext: vi.fn(() => ({ isPending: false, isError: false, data: undefined })),
  useTocHistory: vi.fn(() => ({ data: [] })),
  useTocProposals: vi.fn(() => ({ data: [], refetch: vi.fn() })),
  useFunnel: vi.fn(() => ({ data: { found: 412 } })),
  useSourceDossier: vi.fn(() => ({ data: undefined, isPending: false, isLoading: false, isError: false })),
  useEvidence: vi.fn(() => ({ data: undefined, isPending: false })),
  useFindings: vi.fn(() => ({ data: undefined, isPending: false })),
  useSourceRecords: vi.fn(() => ({ data: undefined, isPending: false })),
}));
// The canvas picture cannot be made in jsdom: a download of it fails.
vi.mock("html-to-image", () => ({
  toPng: vi.fn(() => Promise.reject(new Error("no canvas"))),
  toSvg: vi.fn(() => Promise.reject(new Error("no canvas"))),
}));
vi.mock("../../api/mutations", () => ({ useTocEdit: vi.fn(() => ({ mutate: vi.fn(), isPending: false })) }));

/** The observers that the page made: the element each one watches, and its callback. */
let observers: Array<{ target: Element | null; fire: (entries: Array<{ isIntersecting: boolean }>) => void }> = [];

function renderResult(graph: TocGraph = tocGraphFixture()) {
  vi.mocked(queries.useToc).mockReturnValue({ data: graph, isPending: false } as unknown as ReturnType<typeof queries.useToc>);
  return render(
    <MemoryRouter>
      <ToastProvider>
        <TooltipProvider delayDuration={0}>
          <TocResult taskId={TASK_ID} />
        </TooltipProvider>
      </ToastProvider>
    </MemoryRouter>,
  );
}

/** Whether the page watches the end of Detailed information. */
const watchesTheEnd = () => observers.some((observer) => observer.target?.id === "toc-detail-end");

/** The reader scrolls down to the end of Detailed information. */
function reachTheEnd() {
  const watching = observers.filter((observer) => observer.target?.id === "toc-detail-end");
  act(() => watching[watching.length - 1].fire([{ isIntersecting: true }]));
}

const dialog = () => screen.queryByRole("dialog", { name: TOC_INTENT.title });

beforeEach(() => {
  state.on = true;
  state.publicView = false;
  state.submit.mockReset();
  observers = [];
  window.localStorage.clear();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      private entry: (typeof observers)[number];
      constructor(fire: (typeof observers)[number]["fire"]) {
        this.entry = { target: null, fire };
        observers.push(this.entry);
      }
      observe(target: Element) {
        this.entry.target = target;
      }
      unobserve() {}
      disconnect() {}
    },
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the use-intent question on a theory of change", () => {
  it("opens at the end of Detailed information, and not before", async () => {
    const user = userEvent.setup();
    renderResult();

    expect(dialog()).not.toBeInTheDocument();
    reachTheEnd();

    expect(dialog()).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Yes, as it is" }));
    // The answer is about the task: a theory has no report id.
    const sent = state.submit.mock.calls[0][0];
    expect(sent).toMatchObject({ kind: "use_intent", surface: "toc_result", task_id: TASK_ID, use_intent: "as_is" });
    expect(sent.artefact_id).toBeUndefined();
  });

  it("does not open while an edit form is open, and opens the next time", async () => {
    const user = userEvent.setup();
    renderResult(tocGraphFixture({ can_edit: true }));
    await user.click(screen.getByRole("button", { name: /Add box/ }));

    reachTheEnd();
    expect(dialog()).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    reachTheEnd();
    expect(dialog()).toBeInTheDocument();
  });

  it("opens after an export", async () => {
    const user = userEvent.setup();
    renderResult();

    await user.click(screen.getByRole("button", { name: "Download" }));
    await user.click(screen.getByRole("menuitem", { name: /Image \(PNG\)/ }));

    expect(dialog()).toBeInTheDocument();
  });

  it("waits for the print dialog to close after a PDF export", async () => {
    const user = userEvent.setup();
    vi.spyOn(window, "print").mockImplementation(() => undefined);
    renderResult();

    await user.click(screen.getByRole("button", { name: "Download" }));
    await user.click(screen.getByRole("menuitem", { name: /Report \(PDF\)/ }));
    expect(dialog()).not.toBeInTheDocument();

    act(() => {
      window.dispatchEvent(new Event("afterprint"));
    });
    expect(dialog()).toBeInTheDocument();
  });

  it.each<[string, () => Partial<TocGraph>]>([
    ["with the flag off", () => ((state.on = false), {})],
    ["for a public reader", () => ((state.publicView = true), {})],
    ["while the theory is being checked", () => ({ check_status: "checking" })],
    ["before a report is written", () => ({ report: null })],
  ])("is not on the page %s", (_name, arrange) => {
    renderResult(tocGraphFixture(arrange()));

    expect(watchesTheEnd()).toBe(false);
    expect(screen.queryByRole("button", { name: TOC_INTENT.corner })).not.toBeInTheDocument();
  });
});
