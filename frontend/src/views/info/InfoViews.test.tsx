import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { FaqView } from "./FaqView";
import { WhatsNewView } from "./WhatsNewView";

describe("What's new", () => {
  it("shows Coming next above the months, newest month first, and a feedback link", () => {
    render(
      <MemoryRouter>
        <WhatsNewView />
      </MemoryRouter>,
    );
    const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(headings[0]).toBe("Coming next");
    expect(headings.indexOf("November 2026")).toBeLessThan(headings.indexOf("October 2026"));
    expect(screen.getAllByText("Being tested").length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Provide feedback here" })).toHaveAttribute(
      "href",
      expect.stringContaining("policyatlas@nesta.org.uk"),
    );
  });
});

describe("Frequently asked questions", () => {
  it("answers who Nesta is, how a search works and where the evidence comes from", () => {
    render(
      <MemoryRouter>
        <FaqView />
      </MemoryRouter>,
    );
    expect(screen.getByRole("heading", { name: /Who is Nesta/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "How does an evidence search work?" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "OpenAlex" })).toHaveAttribute("href", "https://openalex.org/");
    expect(screen.getByRole("link", { name: "Overton" })).toHaveAttribute("href", "https://www.overton.io/");
    expect(screen.getByText("The six steps of an evidence search.")).toBeInTheDocument();
  });
});
