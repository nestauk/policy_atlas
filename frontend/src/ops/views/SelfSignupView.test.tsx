import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { opsMock } from "../mock";
import { pick, renderOps, withOpsMock } from "../testing";

withOpsMock();

function row(domain: string) {
  return screen.getByRole("cell", { name: domain }).closest("tr") as HTMLElement;
}

async function openMenu(user: ReturnType<typeof userEvent.setup>, domain: string, item: string) {
  await user.click(screen.getByRole("button", { name: `Actions for ${domain}` }));
  await user.click(await screen.findByRole("menuitem", { name: item }));
}

describe("Self-signup", () => {
  it("is reached from People and lists each domain with its organisation, waiting requests and state", async () => {
    const user = userEvent.setup();
    renderOps("/people");
    await user.click(await screen.findByRole("link", { name: "Self-signup" }));
    await screen.findByRole("heading", { name: "Self-signup" });
    expect(screen.getByText(/Self-signup is on/)).toBeInTheDocument();
    expect(within(row("nesta.org.uk")).getByText("On")).toBeInTheDocument();
    const off = row("westbury.example");
    expect(off).toHaveTextContent("Westbury Council");
    expect(within(off).getByText("Off")).toBeInTheDocument();
    expect(within(off).getByRole("cell", { name: "2" })).toBeInTheDocument();
  });

  it("turns the whole sweep off after a confirmation", async () => {
    const user = userEvent.setup();
    renderOps("/self-signup");
    await user.click(await screen.findByRole("button", { name: "Turn off…" }));
    const dialog = await screen.findByRole("dialog", { name: "Turn off self-signup?" });
    expect(opsMock.writes).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: "Turn off" }));
    expect(await screen.findByText(/Self-signup is off\. No one gets an account/)).toBeInTheDocument();
    expect(opsMock.writes.at(-1)).toMatchObject({ path: "/api/v1/ops/self-signup", body: { enabled: false } });
  });

  it("says how many waiting requests get an invitation before it turns a domain on", async () => {
    const user = userEvent.setup();
    renderOps("/self-signup");
    await screen.findByRole("heading", { name: "Self-signup" });
    await openMenu(user, "westbury.example", "Turn on…");
    const dialog = await screen.findByRole("dialog", { name: "Turn on westbury.example?" });
    expect(dialog).toHaveTextContent("2 requests already waiting get an account too");
    await user.click(within(dialog).getByRole("button", { name: "Turn on" }));
    expect(await within(row("westbury.example")).findByText("On")).toBeInTheDocument();
  });

  it("adds a domain that starts off, and shows the server's refusal for one already listed", async () => {
    const user = userEvent.setup();
    renderOps("/self-signup");
    await user.click(await screen.findByRole("button", { name: "Add domain" }));
    const dialog = await screen.findByRole("dialog", { name: "Add domain" });
    await user.type(within(dialog).getByLabelText("Email domain"), "nesta.org.uk");
    await pick(user, "Organisation", "Nesta");
    await user.click(within(dialog).getByRole("button", { name: "Add domain" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(/already belongs to an organisation/);

    await user.clear(within(dialog).getByLabelText("Email domain"));
    await user.type(within(dialog).getByLabelText("Email domain"), "DHSC.example");
    await user.click(within(dialog).getByRole("button", { name: "Add domain" }));
    expect(await within(await screen.findByRole("row", { name: /dhsc\.example/ })).findByText("Off")).toBeInTheDocument();
  });

  it("removes a domain after a confirmation", async () => {
    const user = userEvent.setup();
    renderOps("/self-signup");
    await screen.findByRole("heading", { name: "Self-signup" });
    await openMenu(user, "westbury.gov.uk", "Remove…");
    const dialog = await screen.findByRole("dialog", { name: "Remove westbury.gov.uk?" });
    await user.click(within(dialog).getByRole("button", { name: "Remove domain" }));
    await screen.findByText("Removed westbury.gov.uk");
    expect(screen.queryByRole("cell", { name: "westbury.gov.uk" })).not.toBeInTheDocument();
  });
});
