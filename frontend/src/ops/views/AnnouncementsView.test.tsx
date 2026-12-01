import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { opsMock } from "../mock";
import { renderOps, withOpsMock } from "../testing";

withOpsMock();

/** A cell's words, with the figures' narrow spaces as plain ones. */
const words = (cell: HTMLElement) => cell.textContent?.replace(/\s+/g, " ");
/** The sent table's rows (the drafts have a table of their own). */
const rows = () => within(screen.getByRole("table", { name: "Emails" })).getAllByRole("row").slice(1);

describe("Emails", () => {
  it("lists every email sent, newest first, with who sent it and its result", async () => {
    renderOps("/announcements");
    await screen.findByRole("heading", { name: "Emails" });
    expect(screen.getByRole("link", { name: "New email" })).toHaveAttribute("href", "/announcements/new");
    expect(rows().map((row) => within(row).getAllByRole("cell")[0].textContent)).toEqual([
      "What's new: theory of change maps",
      "Your pilot starts on Monday",
      "Sign-in now needs an authenticator app",
    ]);
    expect(rows()[0]).toHaveTextContent(/Product update.*Spring pilot, Nesta, 1 person.*You.*77 sent · 2 failed/);
    expect(rows()[1]).toHaveTextContent(/Service notice.*Spring pilot.*Ana Ruiz.*17 sent$/);
  });

  it("says Sending: N of M while rows wait", async () => {
    const [first] = opsMock.announcements;
    first.created_at = new Date().toISOString();
    first.recipients = first.recipients.map((row, index) => (index < 10 && row.status === "sent" ? { ...row, status: "pending" } : row));
    renderOps("/announcements");
    await screen.findByRole("heading", { name: "Emails" });
    expect(rows()[0]).toHaveTextContent("Sending: 67 of 79");
  });

  it("says so when nothing was sent yet", async () => {
    opsMock.announcements = [];
    renderOps("/announcements");
    expect(await screen.findByText("No emails yet.")).toBeInTheDocument();
  });

  it("lists the drafts above the sent emails, with who last saved each and when in one cell", async () => {
    opsMock.drafts[0].updated_at = new Date(Date.now() - 2 * 3_600_000).toISOString();
    renderOps("/announcements");
    const drafts = await screen.findByRole("table", { name: "Drafts" });
    expect(screen.getByRole("heading", { name: "Drafts" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Sent" })).toBeInTheDocument();
    const [first, second] = within(drafts).getAllByRole("row").slice(1);
    expect(within(first).getAllByRole("cell").map(words)).toEqual([
      "Spring pilot: week two",
      "Product update",
      "Ana Ruiz · 2 h ago",
    ]);
    expect(within(first).getByRole("link", { name: "Spring pilot: week two" })).toHaveAttribute(
      "href",
      `/announcements/drafts/${opsMock.drafts[0].draft_id}`,
    );
    // No subject yet, and no name: the quiet words and the time alone.
    expect(within(second).getAllByRole("cell").map(words)).toEqual([
      "(no subject)",
      "Service notice",
      "1 d ago",
    ]);
  });

  it("has no headings when there are no drafts", async () => {
    opsMock.drafts = [];
    renderOps("/announcements");
    await screen.findByRole("table", { name: "Emails" });
    expect(screen.queryByRole("table", { name: "Drafts" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Sent" })).toBeNull();
  });
});
