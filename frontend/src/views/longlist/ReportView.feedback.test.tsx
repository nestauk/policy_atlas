/**
 * The use-intent question on an Options scoping comparison report (in-app
 * feedback, element C): when the page mounts it, what opens it, and what it
 * sends. While a follow-up is due, the page asks that question. The dialog
 * itself is tested in `feedback/UseIntentPrompt.test.tsx`.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as queries from "../../api/queries";
import { mockScopingReport } from "../../mock/assessmentFixtures";
import { TooltipProvider } from "../../ui/radix/Tooltip";
import { SCOPING_INTENT } from "../feedback/questions";
import { ReportView } from "./ReportView";

const state = vi.hoisted(() => ({
  elements: [] as string[],
  due: [] as unknown[],
  publicView: false,
  submit: vi.fn(),
  shown: vi.fn(),
}));
vi.mock("../../lib/feedback", () => ({ feedbackEnabled: (element: string) => state.elements.includes(element) }));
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
  useFollowUps: () => ({ data: state.due, isPending: false }),
  useMarkFollowUpsShown: () => ({ mutate: state.shown }),
}));
vi.mock("../../auth", () => ({ useAuth: () => ({ user: { sub: "ada" } }) }));
vi.mock("../../api/queries", () => ({
  useTaskReport: vi.fn(),
  useTask: vi.fn(() => ({ data: { name: "Heating", active_run: null } })),
  useLonglist: vi.fn(() => ({ data: { options: [] } })),
}));
vi.mock("../../api/mutations", () => ({
  useStartAssessments: vi.fn(() => ({ mutate: vi.fn(), isPending: false, isError: false })),
  useRewriteReport: vi.fn(() => ({ mutate: vi.fn(), isPending: false, isError: false })),
}));

const TASK_ID = "11111111-1111-1111-1111-111111111111";
const OPTION_ID = "22222222-2222-2222-2222-222222222222";
const REPORT = mockScopingReport(OPTION_ID, 4);
/** The last section of the report: it has no section with the role `conclusions`. */
const LAST_SECTION = /^section-\d+-questions-for-decision-makers/;

/** The observers that the page made: the element each one watches, and its callback. */
let observers: Array<{ target: Element | null; fire: (entries: Array<{ isIntersecting: boolean }>) => void }> = [];

function renderReport(report: unknown = REPORT) {
  vi.mocked(queries.useTaskReport).mockReturnValue({
    isPending: false,
    data: { report, reason: null, option: null, to_assess: 0 },
  } as unknown as ReturnType<typeof queries.useTaskReport>);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <MemoryRouter>
          <ReportView taskId={TASK_ID} />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

const dialog = () => screen.queryByRole("dialog", { name: SCOPING_INTENT.title });

beforeEach(() => {
  state.elements = ["use_intent_scoping"];
  state.due = [];
  state.publicView = false;
  state.submit.mockReset();
  state.shown.mockReset();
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

describe("the use-intent question on an options report", () => {
  it("opens at the last section, and not before, and the answer is about the report", async () => {
    const user = userEvent.setup();
    renderReport();

    expect(dialog()).not.toBeInTheDocument();
    // The page watches one element for the question: the last section.
    const watching = observers.filter((observer) => observer.target?.id.startsWith("section-"));
    expect(watching.map((observer) => observer.target?.id)).toEqual([expect.stringMatching(LAST_SECTION)]);
    act(() => watching[0].fire([{ isIntersecting: false }]));
    expect(dialog()).not.toBeInTheDocument();

    act(() => watching[0].fire([{ isIntersecting: true }]));

    expect(dialog()).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "No" }));
    expect(state.submit.mock.calls[0][0]).toMatchObject({
      kind: "use_intent",
      surface: "scoping_report",
      task_id: TASK_ID,
      artefact_id: REPORT.page!.artefact_id,
      use_intent: "no",
    });
    // The reasons are the reasons of an options report.
    expect(screen.getByRole("button", { name: "Missing options" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Assessment seems wrong" })).toBeInTheDocument();
  });

  it.each([
    ["the flag is off", () => void (state.elements = []), REPORT],
    ["the reader is on the public page", () => void (state.publicView = true), REPORT],
    ["the report has no written page", () => undefined, { ...REPORT, page: null }],
  ])("is not on the page when %s", (_name, arrange, report) => {
    arrange();
    renderReport(report);

    expect(observers.filter((observer) => observer.target?.id.startsWith("section-"))).toEqual([]);
    expect(dialog()).not.toBeInTheDocument();
  });

  it("asks the follow-up at the same trigger when one is due for the report", async () => {
    const artefactId = REPORT.page!.artefact_id;
    state.elements = ["use_intent_scoping", "use_follow_up"];
    state.due = [{ task_id: TASK_ID, target_type: "report", target_id: artefactId }];
    const user = userEvent.setup();
    renderReport();

    const watching = observers.filter((observer) => observer.target?.id.startsWith("section-"));
    expect(watching.map((observer) => observer.target?.id)).toEqual([expect.stringMatching(LAST_SECTION)]);
    act(() => watching[0].fire([{ isIntersecting: true }]));

    expect(dialog()).not.toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Did you use this options report in your work?" })).toBeInTheDocument();
    expect(state.shown).toHaveBeenCalledWith([{ target_type: "report", target_id: artefactId }]);
    await user.click(screen.getByRole("button", { name: "Yes, as it was" }));
    expect(state.submit).toHaveBeenCalledWith({
      kind: "use_outcome",
      surface: "output_follow_up",
      task_id: TASK_ID,
      artefact_id: artefactId,
      use_outcome: "as_is",
    });
  });
});
