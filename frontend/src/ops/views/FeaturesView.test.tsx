import { readFileSync } from "node:fs";

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { featureName, noFeatures } from "../api";
import { apiError, opsMock } from "../mock";
import { holdWrites, renderOps, withOpsMock } from "../testing";

withOpsMock();

async function openFeatures() {
  renderOps("/features");
  await screen.findByRole("table", { name: "Defaults" });
  return userEvent.setup();
}

/** The table's body rows, each as its text (read under an open dialog too). */
const rowsOf = (name: string) =>
  within(screen.getByRole("table", { name, hidden: true }))
    .getAllByRole("row", { hidden: true })
    .slice(1)
    .map((row) => row.textContent);

async function rowMenu(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(screen.getByRole("button", { name: `Actions for ${name}` }));
  return screen.findByRole("menu", { name: `Actions for ${name}` });
}

/** The failed dialogs' second sentence on this tab. */
const SAVED_NOW = "The table shows what is saved now. Try again, or close.";

/** Fail the next write to `path` once with a 500, then answer as usual. */
function failOnce(path: string) {
  opsMock.override = (method, at) => {
    if (method !== "POST" || at !== path) return undefined;
    opsMock.override = undefined;
    return apiError(500, "internal", "boom");
  };
}

describe("the Features tab", () => {
  it("shows the defaults in their order and every subject with a setting", async () => {
    await openFeatures();
    expect(
      screen.getByText(/^A feature is a part of Policy Atlas \(eg, a capability\) that is on or off for each person\./),
    ).toBeInTheDocument();
    expect(rowsOf("Defaults")).toEqual([
      "Evidence searchOn25 of 25",
      "Theory of changeOff19 of 25",
      "Options scopingOff21 of 25",
    ]);
    const headers = within(screen.getByRole("table", { name: "Settings" }))
      .getAllByRole("columnheader")
      .map((cell) => cell.textContent);
    expect(headers).toEqual(["Name", "Kind", "People", "Evidence search", "Theory of change", "Options scoping", "Actions"]);
    // Organisations, then cohorts, then people, each by name.
    expect(rowsOf("Settings")).toEqual([
      "NestaOrganisation4InheritInheritOn",
      "Spring pilotCohort18InheritOnOn",
      "Mara Okaformara.okafor@nesta.org.ukPerson—InheritOnInherit",
      "Tom Ellistom.ellis@nesta.org.ukPerson—InheritInheritOff",
    ]);
  });

  it("finds a subject by name or email, and says when none matches", async () => {
    const user = await openFeatures();
    const search = screen.getByRole("searchbox", { name: "Find a person, cohort or organisation" });
    await user.type(search, "tom.ellis");
    expect(rowsOf("Settings")).toHaveLength(1);
    await user.clear(search);
    await user.type(search, "nobody");
    expect(screen.getByText("No settings match.")).toBeInTheDocument();
  });

  it("with no settings says so, with no search field", async () => {
    for (const subject of [...opsMock.people, ...opsMock.cohorts, ...opsMock.organisations]) subject.features = noFeatures();
    await openFeatures();
    expect(screen.getByText("No settings yet.")).toBeInTheDocument();
    expect(screen.getByText("Everyone gets the defaults.")).toBeInTheDocument();
    expect(screen.queryByRole("searchbox")).toBeNull();
    expect(screen.queryByRole("table", { name: "Settings" })).toBeNull();
  });

  it("says when the features could not load, and tries again", async () => {
    opsMock.override = (_method, path) =>
      path === "/api/v1/ops/features" ? apiError(500, "internal", "boom") : undefined;
    renderOps("/features");
    const failed = await screen.findByRole("alert");
    expect(failed).toHaveTextContent("Could not load the features. Try again");
    opsMock.override = undefined;
    await userEvent.setup().click(within(failed).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("table", { name: "Defaults" })).toBeInTheDocument();
  });

  it("names every feature the API contract lists", async () => {
    const contract = JSON.parse(readFileSync("openapi-ops.json", "utf8")) as {
      components: { schemas: { FeatureSettings: { properties: Record<string, unknown> } } };
    };
    const keys = Object.keys(contract.components.schemas.FeatureSettings.properties);
    expect(keys.length).toBeGreaterThan(0);
    await openFeatures();
    const table = screen.getByRole("table", { name: "Defaults" });
    for (const key of keys) {
      // An unnamed key would show as itself.
      expect(featureName(key)).not.toBe(key);
      expect(within(table).getByText(featureName(key))).toBeInTheDocument();
    }
  });

  it("turns a default on behind a dialog that names the feature and the count", async () => {
    const user = await openFeatures();
    await user.click(within(await rowMenu(user, "Theory of change")).getByRole("menuitem", { name: "Turn on by default…" }));
    const dialog = await screen.findByRole("dialog", { name: "Turn on Theory of change by default?" });
    expect(dialog).toHaveTextContent(
      "Everyone gets Theory of change, unless a setting on the person, their cohort or their organisation says off. Today 19 of 25 people have it.",
    );

    // A failure says so in the failed dialog; Try again sends it again.
    failOnce("/api/v1/ops/features/theory_of_change/default");
    await user.click(within(dialog).getByRole("button", { name: "Turn on" }));
    const failed = await screen.findByRole("dialog", { name: "Could not change the default." });
    expect(failed).toHaveTextContent(SAVED_NOW);
    expect(rowsOf("Defaults")[1]).toBe("Theory of changeOff19 of 25");
    await user.click(within(failed).getByRole("button", { name: "Try again" }));

    expect(await screen.findByText("Theory of change is on by default")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(rowsOf("Defaults")[1]).toBe("Theory of changeOn25 of 25");
    expect(opsMock.writes.at(-1)).toEqual({
      method: "POST",
      path: "/api/v1/ops/features/theory_of_change/default",
      body: { enabled: true },
    });
    // On now, so its menu offers the way back.
    expect(within(await rowMenu(user, "Theory of change")).getByRole("menuitem", { name: "Turn off by default…" })).toBeInTheDocument();
  });

  it("moves a row up or down and saves the order at once; the ends have no move past them", async () => {
    const user = await openFeatures();
    const first = await rowMenu(user, "Evidence search");
    expect(within(first).getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "Turn off by default…",
      "Move down",
    ]);
    await user.keyboard("{Escape}");
    const last = await rowMenu(user, "Options scoping");
    expect(within(last).getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "Turn on by default…",
      "Move up",
    ]);
    await user.keyboard("{Escape}");

    const names = () => rowsOf("Defaults").map((row) => row?.replace(/O(n|ff)\d.*$/, ""));
    await user.click(within(await rowMenu(user, "Theory of change")).getByRole("menuitem", { name: "Move down" }));
    expect(await screen.findByText("Order saved")).toBeInTheDocument();
    expect(names()).toEqual(["Evidence search", "Options scoping", "Theory of change"]);
    expect(opsMock.writes.at(-1)).toEqual({
      method: "POST",
      path: "/api/v1/ops/features/order",
      body: { features: ["evidence_search", "options_scoping", "theory_of_change"] },
    });

    await user.click(within(await rowMenu(user, "Theory of change")).getByRole("menuitem", { name: "Move up" }));
    await waitFor(() => expect(opsMock.writes).toHaveLength(2));
    await waitFor(() => expect(names()).toEqual(["Evidence search", "Theory of change", "Options scoping"]));
    expect(opsMock.writes.at(-1)?.body).toEqual({ features: ["evidence_search", "theory_of_change", "options_scoping"] });

    // A move that fails puts the row back and says so.
    failOnce("/api/v1/ops/features/order");
    await user.click(within(await rowMenu(user, "Theory of change")).getByRole("menuitem", { name: "Move up" }));
    expect(await screen.findByRole("dialog", { name: "Could not save the order." })).toHaveTextContent(SAVED_NOW);
    await waitFor(() => expect(rowsOf("Defaults")[1]).toMatch(/^Theory of change/));
  });

  it("starts no second move while an order save runs", async () => {
    const order = holdWrites("/api/v1/ops/features/order");
    const user = await openFeatures();
    await user.click(within(await rowMenu(user, "Theory of change")).getByRole("menuitem", { name: "Move down" }));
    // The row has moved while the save runs; the next move waits for it.
    await waitFor(() => expect(rowsOf("Defaults")[2]).toMatch(/^Theory of change/));
    const menu = await rowMenu(user, "Evidence search");
    await user.click(within(menu).getByRole("menuitem", { name: "Move down" }));
    expect(order.sent()).toBe(1);

    order.release();
    expect(await screen.findByText("Order saved")).toBeInTheDocument();
    expect(order.sent()).toBe(1);
  });
});
