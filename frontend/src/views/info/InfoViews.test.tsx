import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, MemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { publicRouter } from "../../routes";
import { FaqView } from "./FaqView";
import { WhatsNewView } from "./WhatsNewView";

describe("What's new", () => {
  it("shows what is coming above the months, newest month first, and a feedback link", () => {
    render(
      <MemoryRouter>
        <WhatsNewView />
      </MemoryRouter>,
    );
    const headings = screen.getAllByRole("heading").map((h) => h.textContent);
    expect(headings.indexOf("Features coming soon")).toBeLessThan(headings.indexOf("November 2026"));
    expect(headings.indexOf("November 2026")).toBeLessThan(headings.indexOf("October 2026"));
    expect(screen.getAllByText("Testing").length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Provide feedback here" })).toHaveAttribute(
      "href",
      expect.stringContaining("policyatlas@nesta.org.uk"),
    );
  });
  it("says what a status means when the reader points at it", async () => {
    render(
      <MemoryRouter>
        <WhatsNewView />
      </MemoryRouter>,
    );
    await userEvent.hover(screen.getByText("Planned"));
    expect((await screen.findAllByText(/We have decided to build this/)).length).toBeGreaterThan(0);
  });
});

describe("Frequently asked questions", () => {
  it("answers who Nesta is, how a search works and where the evidence comes from", () => {
    render(
      <MemoryRouter>
        <FaqView />
      </MemoryRouter>,
    );
    expect(screen.getByRole("heading", { name: /What is Nesta/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "How does an evidence search work?" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^OpenAlex/ })).toHaveAttribute("href", "https://openalex.org/");
    expect(screen.getByRole("link", { name: /^Overton/ })).toHaveAttribute("href", "https://www.overton.io/");
    expect(screen.getByText("The six steps of an evidence search.")).toBeInTheDocument();
  });
  it("has a contents list in which every entry points at a heading on the page", () => {
    const { container } = render(
      <MemoryRouter>
        <FaqView />
      </MemoryRouter>,
    );
    const links = within(screen.getByRole("navigation", { name: "Contents" })).getAllByRole("link");
    expect(links).toHaveLength(container.querySelectorAll("h2, h3").length);
    for (const link of links) {
      expect(container.querySelector(link.getAttribute("href") ?? "")?.tagName).toMatch(/^H[23]$/);
    }
  });
});

describe("A signed-out reader", () => {
  it("sees an information page between the site header, with a link to the home page, and the site footer", async () => {
    const router = createMemoryRouter(publicRouter.routes, { initialEntries: ["/faq"] });
    render(<RouterProvider router={router} />);
    // The page loads when opened.
    expect(await screen.findByRole("heading", { name: "Frequently asked questions" })).toHaveFocus();
    expect(screen.getByRole("link", { name: "Policy Atlas" })).toHaveAttribute("href", "/");
    expect(within(screen.getByRole("contentinfo")).getByRole("link", { name: "What's new" })).toHaveAttribute("href", "/whats-new");
  });
});
