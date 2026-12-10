import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router";
import { describe, expect, it, vi } from "vitest";

import type { components } from "../../api/gen/types";
import { MOCK_BOILER_ASSESSMENT, MOCK_LICENSING_ASSESSMENT } from "../../mock/assessmentFixtures";
import { TooltipProvider } from "../../ui/radix/Tooltip";
import { AssessmentPage } from "./AssessmentPage";
import { assessmentMarkdown } from "./assessmentPresentation";

type AssessmentOut = components["schemas"]["OptionAssessmentOut"];

// In-app feedback: the thumbs at the foot of the page. Off in each test but its own.
const feedback = vi.hoisted(() => ({ elements: [] as string[], submit: vi.fn() }));
vi.mock("../../lib/feedback", () => ({
  feedbackEnabled: (element: string) => feedback.elements.includes(element),
}));
vi.mock("../../api/feedback", () => ({
  useFeedback: () => ({ data: [] }),
  useSubmitFeedback: () => ({ mutate: feedback.submit, isPending: false, isError: false }),
  useRetractFeedback: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
}));

function LocationProbe() {
  return <p data-testid="location">{useLocation().search}</p>;
}

function renderPage(assessment: AssessmentOut) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <MemoryRouter>
          <AssessmentPage taskId="t1" optionId="o1" assessment={assessment} where="the United Kingdom" header={<h1>The option</h1>} />
          <LocationProbe />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

/** Open a closed section by its heading and return it. */
async function openSection(user: ReturnType<typeof userEvent.setup>, heading: string | RegExp) {
  await user.click(screen.getByRole("button", { name: heading }));
  return screen.getByRole("button", { name: heading }).closest("section")!;
}

describe("AssessmentPage", () => {
  it("names the schemes' section by the data: tried, or comparable policies", () => {
    renderPage(MOCK_BOILER_ASSESSMENT);
    expect(screen.getByRole("button", { name: /^Where it has been tried/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Comparable policies/ })).not.toBeInTheDocument();
  });

  it("an untried option's section is Comparable policies, each row saying why it compares", async () => {
    const user = userEvent.setup();
    renderPage(MOCK_LICENSING_ASSESSMENT);
    const section = await openSection(user, /^Comparable policies/);
    expect(within(section).getByText("Autonomous vehicle permits")).toBeInTheDocument();
    expect(within(section).getAllByText("Comparable because")).toHaveLength(3);
  });

  it("with both its own schemes and related ones, sets the related ones under Comparable policies inside the tried section", async () => {
    const user = userEvent.setup();
    const [first, ...rest] = MOCK_BOILER_ASSESSMENT.schemes!;
    renderPage({
      ...MOCK_BOILER_ASSESSMENT,
      schemes: [...rest, { ...first, scheme: "A related scheme", comparable_because: "it also sets a date for new heating." }],
    });
    const section = await openSection(user, /^Where it has been tried/);
    const part = within(section).getByRole("heading", { level: 3, name: "Comparable policies" });
    expect(part.nextElementSibling).toHaveTextContent("A related scheme");
    expect(part.nextElementSibling).not.toHaveTextContent(rest[0].scheme);
  });

  it("when every scheme is related, the section itself is Comparable policies, with no part of that name inside", async () => {
    const user = userEvent.setup();
    renderPage(MOCK_LICENSING_ASSESSMENT);
    const section = await openSection(user, /^Comparable policies/);
    expect(within(section).queryByRole("heading", { level: 3, name: "Comparable policies" })).not.toBeInTheDocument();
  });

  it("stacks the chain: every box with its layer, a sentence and the evidence link beside every step, one critical mark", async () => {
    const user = userEvent.setup();
    renderPage(MOCK_LICENSING_ASSESSMENT);
    const section = await openSection(user, /^How it is meant to work/);
    const chain = within(section).getByRole("list", { name: /step by step/ });
    for (const box of MOCK_LICENSING_ASSESSMENT.chain!.boxes) expect(within(chain).getByText(box.text)).toBeInTheDocument();
    expect(within(chain).getAllByText("Output")).toHaveLength(2);
    expect(within(chain).getByText("Impact")).toBeInTheDocument();
    for (const step of MOCK_LICENSING_ASSESSMENT.chain!.steps) expect(within(chain).getByText(step.known)).toBeInTheDocument();
    expect(within(chain).getAllByRole("link", { name: "Evidence for this step" })).toHaveLength(5);
    expect(within(chain).getAllByRole("img", { name: "Critical connection" })).toHaveLength(1);
  });

  it("leads each step's evidence link to the paragraph the data names, with its plot there", async () => {
    const user = userEvent.setup();
    renderPage(MOCK_LICENSING_ASSESSMENT);
    const how = await openSection(user, /^How it is meant to work/);
    expect(within(how).getAllByRole("link", { name: "Evidence for this step" })[2]).toHaveAttribute("href", "#evidence-step-l3");
    await openSection(user, /^What the evidence shows/);
    const paragraph = document.getElementById("evidence-step-l3")!;
    expect(paragraph).toHaveTextContent(/^Turning findings into sound decisions/);
    for (const step of MOCK_LICENSING_ASSESSMENT.chain!.steps) {
      expect(within(document.getElementById(`evidence-step-${step.key}`)!).getByRole("group", { name: /Strongly supports/ })).toBeInTheDocument();
    }
  });

  it("draws each document on a step's plot at the weight the data gives it", async () => {
    const user = userEvent.setup();
    renderPage(MOCK_LICENSING_ASSESSMENT);
    await openSection(user, /^What the evidence shows/);
    const step = MOCK_LICENSING_ASSESSMENT.chain!.steps[0];
    const heights = within(document.getElementById(`evidence-step-${step.key}`)!)
      .getAllByTestId("balance-block")
      .map((block) => (block as HTMLElement).style.height);
    const expected = step.placements
      .filter((placement) => placement.support !== "not_about")
      .map((placement) => `${Math.max(4, Math.round(placement.weight * 40))}px`);
    expect(heights.sort()).toEqual(expected.sort());
  });

  it("shows a sourced sentence's citation and no text about unsourced ones", () => {
    renderPage(MOCK_BOILER_ASSESSMENT);
    const findings = screen.getByRole("heading", { name: "Key findings" }).closest("section")!;
    expect(within(findings).getAllByRole("button").length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toMatch(/unsourced|not cited|own reasoning|general knowledge|model's own/i);
  });

  it("keeps a flagged sentence visible with its flag", async () => {
    const user = userEvent.setup();
    renderPage(MOCK_BOILER_ASSESSMENT);
    const section = await openSection(user, /^Potential impact/);
    expect(within(section).getByRole("button", { name: "Unsupported: This figure was not found in the cited lines." })).toBeInTheDocument();
  });

  it("shows a table row's reference number, which opens its document", async () => {
    const user = userEvent.setup();
    renderPage(MOCK_BOILER_ASSESSMENT);
    const cite = MOCK_BOILER_ASSESSMENT.schemes!.find((row) => row.cites.length > 0)!.cites[0];
    const reference = MOCK_BOILER_ASSESSMENT.page!.references!.find(
      (entry) => entry.source_id === cite.task_source_snapshot_id,
    )!;
    const section = await openSection(user, /^Where it has been tried/);
    const marker = within(section).getAllByRole("button", { name: `Open ${reference.title}` })[0];
    expect(marker).toHaveTextContent(`[${reference.n}]`);
    await user.click(marker);
    expect(screen.getByTestId("location")).toHaveTextContent(`?source=${cite.task_source_snapshot_id}&option=o1`);
  });

  it("gives each document of a table row its own marker, each opening that document", async () => {
    const user = userEvent.setup();
    const [one, two] = MOCK_BOILER_ASSESSMENT.page!.references!;
    const cite = (reference: typeof one) => ({ document: "D001", line_from: 1, line_to: 2, task_source_snapshot_id: reference.source_id! });
    const [row, ...rest] = MOCK_BOILER_ASSESSMENT.schemes!;
    renderPage({ ...MOCK_BOILER_ASSESSMENT, schemes: [{ ...row, cites: [cite(two), cite(one)] }, ...rest] });
    const section = await openSection(user, /^Where it has been tried/);
    for (const reference of [one, two]) {
      const marker = within(section).getAllByRole("button", { name: `Open ${reference.title}` })[0];
      expect(marker).toHaveTextContent(`[${reference.n}]`);
      await user.click(marker);
      expect(screen.getByTestId("location")).toHaveTextContent(`?source=${reference.source_id}&option=o1`);
    }
  });

  it("opens and closes every section with Show all and Hide all", async () => {
    const user = userEvent.setup();
    renderPage(MOCK_BOILER_ASSESSMENT);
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

  it("lines up each preference under the ratings in the header, with its words, result and reason, and not in the contents", () => {
    renderPage({
      ...MOCK_BOILER_ASSESSMENT,
      preference_checks: [
        ...MOCK_BOILER_ASSESSMENT.preference_checks!,
        { id: "p3", preference: "Use existing powers", result: "met", reason: "Building rules already exist." },
      ],
    });
    const header = screen.getByRole("heading", { level: 1, name: "The option" }).closest("header")!;
    const preferences = within(header).getByRole("list", { name: "Your preferences" });
    expect(header.querySelector("dl")!.compareDocumentPosition(preferences)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    const line = within(preferences).getByText("Use existing powers").closest("li")!;
    expect(within(line).getByText("Met")).toBeInTheDocument();
    expect(within(line).getByText("Building rules already exist.")).toBeInTheDocument();
    expect(within(preferences).getByText("Not met")).toBeInTheDocument();
    expect(within(preferences).getByText("Cannot tell")).toBeInTheDocument();
    for (const contents of screen.getAllByRole("navigation", { name: "Contents" })) {
      expect(within(contents).queryByText("Your preferences")).not.toBeInTheDocument();
    }
  });

  it("shows no preferences when there are none", () => {
    renderPage({ ...MOCK_BOILER_ASSESSMENT, preference_checks: [] });
    expect(screen.queryByText("Your preferences")).not.toBeInTheDocument();
  });

  it("states its basis and opens the search plan by lane", async () => {
    const user = userEvent.setup();
    renderPage(MOCK_BOILER_ASSESSMENT);
    expect(screen.getByText("140 documents: 38 read in full, 102 as abstract only. 34 searches.")).toBeInTheDocument();
    // Its own level-2 heading, so the lanes are not read as part of the last section.
    const plan = screen.getByRole("heading", { level: 2, name: /What we searched for/ });
    await user.click(within(plan).getByRole("button"));
    expect(screen.getByRole("heading", { level: 3, name: "Effects" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "The case against" })).toBeInTheDocument();
  });

  it("says when the option's design changed since the assessment", () => {
    renderPage({ ...MOCK_BOILER_ASSESSMENT, current: false });
    expect(screen.getByText("This assessment was made before the option's design last changed.")).toBeInTheDocument();
  });

  it("exports the page as Markdown with its ratings, chain, tables, basis and citations", () => {
    const text = assessmentMarkdown(MOCK_BOILER_ASSESSMENT, "Boiler ban", "the United Kingdom");
    expect(text).toMatch(/^# Boiler ban/);
    expect(text).toContain("**In the United Kingdom now:**");
    // The preferences follow the ratings, before the first section.
    expect(text).toMatch(/\*\*In the United Kingdom now:\*\*[^#]*\*\*Your preferences\*\*\n\n- Prefer options that can start within two years: Not met\./);
    expect(text).toMatch(/\. Critical connection: No identified scheme/);
    expect(text).toContain("| Scheme | Place | Period |");
    expect(text).toContain("140 documents: 38 read in full");
    expect(text).toMatch(/\[\d+(,\d+)*\]/);
    expect(text).toContain("## References");
  });

  it("has one action row at its foot, about the whole assessment, when the flag is on", () => {
    renderPage(MOCK_BOILER_ASSESSMENT);
    expect(screen.queryByRole("button", { name: "Bad assessment" })).not.toBeInTheDocument();

    feedback.elements = ["rating_assessment"];
    try {
      renderPage(MOCK_BOILER_ASSESSMENT);
      screen.getByRole("button", { name: "Bad assessment" }).click();
    } finally {
      feedback.elements = [];
    }

    expect(screen.getAllByRole("button", { name: "Bad assessment" })).toHaveLength(1);
    expect(feedback.submit.mock.calls[0][0]).toMatchObject({
      surface: "scoping_assessment",
      target_type: "assessment",
      target_id: MOCK_BOILER_ASSESSMENT.option_assessment_id,
    });
    expect(screen.queryByRole("button", { name: "Report assessment" })).not.toBeInTheDocument();
  });
});
