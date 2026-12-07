import { render, screen, within } from "@testing-library/react";
import { createMemoryRouter, MemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { publicRouter } from "../../routes";
import { FaqView } from "./FaqView";
import { WhatsNewView } from "./WhatsNewView";

describe("What's new", () => {
  it("shows Coming soon above the months, newest month first, and a feedback link", () => {
    render(
      <MemoryRouter>
        <WhatsNewView />
      </MemoryRouter>,
    );
    const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(headings[0]).toBe("Coming soon");
    expect(headings.indexOf("November 2026")).toBeLessThan(headings.indexOf("October 2026"));
    expect(screen.getAllByText("Testing").length).toBeGreaterThan(0);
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
  it("has a contents list in which every entry points at a heading on the page", () => {
    const { container } = render(
      <MemoryRouter>
        <FaqView />
      </MemoryRouter>,
    );
    const links = within(screen.getByRole("navigation", { name: "Contents" })).getAllByRole("link");
    expect(links).toHaveLength(container.querySelectorAll("h2, h3").length);
    for (const link of links) {
      const target = container.querySelector(link.getAttribute("href") ?? "");
      expect(target).toHaveTextContent(link.textContent ?? "");
    }
  });
});

describe("A signed-out reader", () => {
  it("sees the site header, with a link to the home page, above an information page", () => {
    const router = createMemoryRouter(publicRouter.routes, { initialEntries: ["/faq"] });
    render(<RouterProvider router={router} />);
    expect(screen.getByRole("heading", { name: "Frequently asked questions" })).toHaveFocus();
    expect(screen.getByRole("link", { name: "Policy Atlas" })).toHaveAttribute("href", "/");
  });
});
