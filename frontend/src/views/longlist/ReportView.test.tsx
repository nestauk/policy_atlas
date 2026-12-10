import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as mutations from "../../api/mutations";
import * as queries from "../../api/queries";
import { mockScopingReport } from "../../mock/assessmentFixtures";
import { TooltipProvider } from "../../ui/radix/Tooltip";
import { reportMarkdown } from "./assessmentPresentation";
import { ReportView } from "./ReportView";

vi.mock("../../api/queries", () => ({ useTaskReport: vi.fn(), useTask: vi.fn(), useLonglist: vi.fn() }));
vi.mock("../../api/mutations", () => ({ useStartAssessments: vi.fn(), useRewriteReport: vi.fn() }));

const TASK_ID = "11111111-1111-1111-1111-111111111111";
const OPTION_ID = "22222222-2222-2222-2222-222222222222";
const assessMutate = vi.fn();
const rewriteMutate = vi.fn();

function renderReport(data: unknown) {
  vi.mocked(queries.useTaskReport).mockReturnValue({ isPending: false, data } as unknown as ReturnType<typeof queries.useTaskReport>);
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

const written = (rows = 4, overrides = {}) => ({ report: { ...mockScopingReport(OPTION_ID, rows), ...overrides }, reason: null, option: null, to_assess: 0 });

describe("ReportView", () => {
  beforeEach(() => {
    vi.mocked(queries.useTask).mockReturnValue({ data: { name: "Heating", active_run: null } } as unknown as ReturnType<typeof queries.useTask>);
    vi.mocked(queries.useLonglist).mockReturnValue({ data: { options: [] } } as unknown as ReturnType<typeof queries.useLonglist>);
    vi.mocked(mutations.useStartAssessments).mockReturnValue({ mutate: assessMutate, isPending: false, isError: false } as unknown as ReturnType<typeof mutations.useStartAssessments>);
    vi.mocked(mutations.useRewriteReport).mockReturnValue({ mutate: rewriteMutate, isPending: false, isError: false } as unknown as ReturnType<typeof mutations.useRewriteReport>);
    assessMutate.mockReset();
    rewriteMutate.mockReset();
  });

  it("with one assessed option: no report, and the way to that option's assessment", () => {
    renderReport({ report: null, reason: "one_assessed", option: { option_id: OPTION_ID, name: "Free school meals for all" }, to_assess: 1 });
    expect(screen.getByText("A report compares two or more assessed options.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Read the assessment of Free school meals for all" })).toHaveAttribute(
      "href",
      `/tasks/${TASK_ID}/options/${OPTION_ID}`,
    );
  });

  it("reads as an options paper: the writer's title, the scope line, Key findings, then the paper's headings", () => {
    renderReport(written());
    expect(screen.getByRole("heading", { level: 1, name: "Options for cutting carbon emissions from home heating" })).toBeInTheDocument();
    expect(screen.getByText("Compares 4 options with current policy in the United Kingdom.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Key findings" })).toBeInTheDocument();
    for (const heading of ["Background: current policy", "Options considered", "Comparison of options", "Key differences between the options", "Cross-cutting issues", "Trade-offs", "Interactions between options", "Risks and uncertainties", "Next steps", "Questions for decision makers"]) {
      expect(screen.getByRole("button", { name: new RegExp(`^${heading.replace(/[:]/g, "\\$&")}`) })).toBeInTheDocument();
    }
    expect(screen.getByRole("link", { name: "Read the full baseline" })).toHaveAttribute("href", `/tasks/${TASK_ID}/result?view=baseline`);
  });

  it("compares the options as rows, current policy first, in five columns, with no sort, rank or total", () => {
    renderReport(written(10));
    const table = screen.getByRole("table");
    const columns = within(table).getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(columns).toEqual(["Option", "Potential impact", "Strength of evidence", "Cost", "Deliverability and timescale", "Main risk"]);
    const rows = within(table).getAllByRole("rowheader");
    expect(rows).toHaveLength(11);
    expect(rows[0]).toHaveTextContent("Current policy continues");
    expect(table.textContent).not.toMatch(/rank|total|score|next step/i);
    expect(within(table).queryByRole("button")).not.toBeInTheDocument();
  });

  it("opens an option's assessment from its name in the table", () => {
    renderReport(written());
    expect(within(screen.getByRole("table")).getByRole("link", { name: "Boiler ban" })).toHaveAttribute("href", `/tasks/${TASK_ID}/options/${OPTION_ID}`);
  });

  it("opens the baseline from the current policy row in the table", () => {
    renderReport(written());
    expect(within(screen.getByRole("table")).getByRole("link", { name: "Current policy continues" })).toHaveAttribute(
      "href",
      `/tasks/${TASK_ID}/result?view=baseline`,
    );
  });

  it("leads to each option's assessment under Options considered", async () => {
    const user = userEvent.setup();
    renderReport(written());
    await user.click(screen.getByRole("button", { name: /^Options considered/ }));
    const section = screen.getByRole("button", { name: /^Options considered/ }).closest("section")!;
    expect(within(section).getByRole("link", { name: "Read the assessment of Boiler ban" })).toHaveAttribute("href", `/tasks/${TASK_ID}/options/${OPTION_ID}`);
  });

  it("puts Show all after Key findings, before the first section it opens", () => {
    renderReport(written());
    const keyFindings = screen.getByRole("heading", { name: "Key findings" });
    const showAll = screen.getByRole("button", { name: "Show all" });
    const background = screen.getByRole("button", { name: /^Background: current policy/ });
    expect(keyFindings.compareDocumentPosition(showAll) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(showAll.compareDocumentPosition(background) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("out of date with options to assess: names what it covers, with Assess {m} more", async () => {
    const user = userEvent.setup();
    renderReport({ ...written(2, { out_of_date: true }), to_assess: 1 });
    expect(screen.getByText("This report covers Boiler ban and Standards at sale. Your shortlist has changed since.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Assess 1 more" }));
    expect(assessMutate).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "Rewrite the report" })).not.toBeInTheDocument();
  });

  it("up to date with a shortlisted option not assessed: one line says so, not the out-of-date words", () => {
    renderReport({ ...written(2), to_assess: 1 });
    expect(screen.getByText("1 shortlisted option is not assessed and is not in this report.")).toBeInTheDocument();
    expect(screen.queryByText(/Your shortlist has changed since/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Assess 1 more" })).not.toBeInTheDocument();
  });

  it("out of date with every option assessed: Rewrite the report", async () => {
    const user = userEvent.setup();
    renderReport(written(2, { out_of_date: true }));
    await user.click(screen.getByRole("button", { name: "Rewrite the report" }));
    expect(rewriteMutate).toHaveBeenCalledTimes(1);
  });

  describe("out of date while a run works", () => {
    const running = (state: string) => {
      vi.mocked(queries.useTask).mockReturnValue({
        data: { name: "Heating", capability: "options_scoping", active_run: { capability_run_id: "walk", status: "running", started_at: "2026-01-01T00:00:00Z" } },
      } as unknown as ReturnType<typeof queries.useTask>);
      vi.mocked(queries.useLonglist).mockReturnValue({
        data: { options: [{ option_id: OPTION_ID, assessment: { state, current: true, failure_reason: null, capability_run_id: "walk" } }] },
      } as unknown as ReturnType<typeof queries.useLonglist>);
      renderReport({ ...written(2, { out_of_date: true }), to_assess: 1 });
    };

    it("says the report waits for the options while one is still assessed", () => {
      running("searching");
      expect(screen.getByRole("status")).toHaveTextContent("Report: Waiting for the options");
    });

    it("says the report is being written once the options are done", () => {
      running("assessed");
      expect(screen.getByRole("status")).toHaveTextContent("Report: Writing");
    });
  });

  it("opens and closes every section with Show all and Hide all", async () => {
    const user = userEvent.setup();
    renderReport(written());
    const toggles = () =>
      screen
        .getAllByRole("heading", { level: 2 })
        .filter((heading) => heading.closest("section") !== null)
        .flatMap((heading) => within(heading).queryAllByRole("button"));
    expect(toggles().length).toBeGreaterThan(2);
    await user.click(screen.getByRole("button", { name: "Show all" }));
    for (const toggle of toggles()) expect(toggle).toHaveAttribute("aria-expanded", "true");
    await user.click(screen.getByRole("button", { name: "Hide all" }));
    for (const toggle of toggles()) expect(toggle).toHaveAttribute("aria-expanded", "false");
  });

  it("not written: one line and Rewrite the report", () => {
    renderReport({ report: null, reason: "not_written", option: null, to_assess: 0 });
    expect(screen.getByText("The report was not written.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Rewrite the report" })).toBeInTheDocument();
  });

  it("exports the report as Markdown with its scope line, the comparison table and the citations", () => {
    const report = mockScopingReport(OPTION_ID, 4);
    const text = reportMarkdown(report, "How can the UK cut carbon emissions from home heating?");
    expect(text).toMatch(/^# How can the UK cut carbon emissions from home heating\?/);
    expect(text).toContain(report.scope_line!);
    expect(text).toContain("|  | Potential impact | Strength of evidence | Cost | Deliverability and timescale | Main risk |");
    expect(text).toContain("| Current policy continues |");
    expect(text).toMatch(/\[\d+(,\d+)*\]/);
    expect(text).toContain("## References");
  });
});
