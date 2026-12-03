import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { renderOps, withOpsMock } from "../testing";

/*
 * The design annex's seven scenes, played end to end against the ops mock:
 * the Features tab; a default changed behind its dialog; the People row
 * menu; a person's, a cohort's and an organisation's Manage features page;
 * and the tab once every setting is cleared.
 */

withOpsMock();

type User = ReturnType<typeof userEvent.setup>;

async function openMenu(user: User, name: string) {
  await user.click(await screen.findByRole("button", { name: `Actions for ${name}` }));
  return screen.findByRole("menu", { name: `Actions for ${name}` });
}

async function goTo(user: User, section: string) {
  await user.click(within(screen.getByRole("navigation")).getByRole("link", { name: section }));
}

/** From the Features tab, open a Settings row's Manage features page and clear it. */
async function clearFromSettings(user: User, name: string) {
  await goTo(user, "Features");
  await user.click(within(await openMenu(user, name)).getByRole("menuitem", { name: "Manage features…" }));
  await screen.findByRole("heading", { name: `Features for ${name}` });
  await user.click(screen.getByRole("button", { name: "Clear and inherit" }));
  await screen.findAllByText("Features cleared");
}

describe("managing features", () => {
  it("plays the seven scenes", async () => {
    const user = userEvent.setup();
    renderOps("/people");

    // 1. The Features tab: the defaults, then the four settings rows.
    await screen.findByRole("heading", { name: "People" });
    await goTo(user, "Features");
    const settings = await screen.findByRole("table", { name: "Settings" });
    expect(within(settings).getAllByRole("row")).toHaveLength(5);
    const menu = await openMenu(user, "Theory of change");
    expect(within(menu).getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "Turn on by default…",
      "Move up",
      "Move down",
    ]);

    // 2. Change a default: the confirm dialog, then the row and its count.
    await user.click(within(menu).getByRole("menuitem", { name: "Turn on by default…" }));
    const dialog = await screen.findByRole("dialog", { name: "Turn on Theory of change by default?" });
    expect(dialog).toHaveTextContent("Today 19 of 25 people have it.");
    await user.click(within(dialog).getByRole("button", { name: "Turn on" }));
    expect(await screen.findByText("Theory of change is on by default")).toBeInTheDocument();
    const defaults = screen.getByRole("table", { name: "Defaults" });
    expect(within(defaults).getAllByRole("row")[2]).toHaveTextContent("Theory of changeOn25 of 25");

    // 3. People, with the row menu open on Mara Okafor.
    await goTo(user, "People");
    const maraMenu = await openMenu(user, "Mara Okafor");
    await user.click(within(maraMenu).getByRole("menuitem", { name: "Manage features…" }));

    // 4. A person: her settings and the Current access panel.
    await screen.findByRole("heading", { name: "Features for Mara Okafor" });
    const access = screen.getByRole("region", { name: "Current access" });
    expect(access).toHaveTextContent(/Theory of change: on · from this person/);
    await user.click(within(screen.getByRole("group", { name: "Theory of change" })).getByRole("button", { name: "Inherit" }));
    await user.click(screen.getByRole("button", { name: "Save features" }));
    expect(await screen.findByText("Features saved")).toBeInTheDocument();
    // Theory of change is on by default now (scene 2).
    await waitFor(() => expect(access).toHaveTextContent(/Theory of change: on · from the default/));

    // 5. A cohort, opened from its Settings row.
    await goTo(user, "Features");
    await user.click(within(await openMenu(user, "Spring pilot")).getByRole("menuitem", { name: "Manage features…" }));
    await screen.findByRole("heading", { name: "Features for Spring pilot" });
    expect(screen.getByText(/If someone is in several cohorts with a setting, on wins\.$/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Current access" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Clear and inherit" }));
    expect(await screen.findByText("Features cleared")).toBeInTheDocument();

    // 6. An organisation, from the Organisations row menu.
    await goTo(user, "Organisations");
    await user.click(within(await openMenu(user, "Nesta")).getByRole("menuitem", { name: "Manage features…" }));
    await screen.findByRole("heading", { name: "Features for Nesta" });
    await user.click(screen.getByRole("button", { name: "Clear and inherit" }));
    await screen.findAllByText("Features cleared");

    // 7. No settings: Tom's is the last; once cleared, everyone gets the defaults.
    await clearFromSettings(user, "Tom Ellis");
    await goTo(user, "Features");
    expect(await screen.findByText("No settings yet.")).toBeInTheDocument();
    expect(screen.getByText("Everyone gets the defaults.")).toBeInTheDocument();
  });
});
