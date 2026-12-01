import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router";
import { describe, expect, it } from "vitest";

import type { components } from "../../api/gen/types";
import { MOCK_BOILER_ASSESSMENT, MOCK_LICENSING_ASSESSMENT } from "../../mock/assessmentFixtures";
import { TooltipProvider } from "../../ui/radix/Tooltip";
import { AssessmentPage } from "./AssessmentPage";
import { assessmentMarkdown } from "./assessmentPresentation";

type AssessmentOut = components["schemas"]["OptionAssessmentOut"];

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

  it("lists each preference with Met, Not met or Cannot be checked and its reason", () => {
    renderPage({
      ...MOCK_BOILER_ASSESSMENT,
      preference_checks: [
        ...MOCK_BOILER_ASSESSMENT.preference_checks!,
        { id: "p3", preference: "Use existing powers", result: "met", reason: "Building rules already exist." },
      ],
    });
    const preferences = screen.getByRole("heading", { name: "Your preferences" }).closest("section")!;
    expect(within(preferences).getByText("Met")).toBeInTheDocument();
    expect(within(preferences).getByText("Not met")).toBeInTheDocument();
    expect(within(preferences).getByText("Cannot be checked")).toBeInTheDocument();
    expect(within(preferences).getByText("Building rules already exist.")).toBeInTheDocument();
  });

  it("shows no preferences when there are none", () => {
    renderPage({ ...MOCK_BOILER_ASSESSMENT, preference_checks: [] });
    expect(screen.queryByRole("heading", { name: "Your preferences" })).not.toBeInTheDocument();
  });

  it("states its basis and opens the search plan by lane", async () => {
    const user = userEvent.setup();
    renderPage(MOCK_BOILER_ASSESSMENT);
    expect(screen.getByText("140 documents: 38 read in full, 102 as abstract only. 34 searches.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /What we searched for/ }));
    expect(screen.getByRole("heading", { name: "Effects" })).toBeInTheDocument();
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
    expect(text).toMatch(/\. Critical connection: No identified scheme/);
    expect(text).toContain("| Scheme | Place | Period |");
    expect(text).toContain("140 documents: 38 read in full");
    expect(text).toMatch(/\[\d+(,\d+)*\]/);
    expect(text).toContain("## References");
  });
});
