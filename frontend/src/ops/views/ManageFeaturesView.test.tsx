import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { NESTA, SPRING } from "../mock/fixtures";
import { apiError, json, opsMock } from "../mock";
import { holdWrites, renderOps, withOpsMock } from "../testing";

withOpsMock();

type User = ReturnType<typeof userEvent.setup>;

/** The Inherit · On · Off switch of one feature. */
const featureSwitch = (name: string) => screen.getByRole("group", { name });
const chosen = (name: string) =>
  within(featureSwitch(name))
    .getAllByRole("button")
    .find((button) => button.getAttribute("aria-pressed") === "true")?.textContent;
const choose = (user: User, name: string, choice: string) =>
  user.click(within(featureSwitch(name)).getByRole("button", { name: choice }));
/** Text with the Middot Rule's no-break spaces read as spaces. */
const plain = (text: string | null | undefined) => text?.replace(/\u00a0/g, " ");
/** The grey line under a feature's switch. */
const inheritLine = (name: string) => plain(featureSwitch(name).nextElementSibling?.textContent);
const accessPanel = () => screen.getByRole("region", { name: "Current access" });
const accessLines = () => within(accessPanel()).getAllByRole("listitem").map((item) => plain(item.textContent));

/** Answer the next write to `path` with `response` once. */
function answerOnce(path: string, response: () => Response) {
  opsMock.override = (method, at) => {
    if (method !== "POST" || at !== path) return undefined;
    opsMock.override = undefined;
    return response();
  };
}

describe("Manage features", () => {
  it("shows a person's own settings, what Inherit gives, and their current access with its sources", async () => {
    renderOps("/people/sub-mara/features");
    expect(await screen.findByRole("heading", { name: "Features for Mara Okafor" })).toBeInTheDocument();
    expect(screen.getByText("Nesta · in no cohort")).toBeInTheDocument();
    expect(within(screen.getByRole("main")).getByRole("link", { name: "People" })).toBeInTheDocument();
    expect(screen.getByText("Build and check a theory of change for a policy.")).toBeInTheDocument();
    expect(chosen("Evidence search")).toBe("Inherit");
    expect(inheritLine("Evidence search")).toBe("Inherits the default · on");
    expect(chosen("Theory of change")).toBe("On");
    expect(chosen("Options scoping")).toBe("Inherit");
    expect(inheritLine("Options scoping")).toBe("Inherits Nesta · on");
    expect(accessLines()).toEqual([
      "Evidence search: on · from the default",
      "Theory of change: on · from this person",
      "Options scoping: on · from Nesta",
    ]);
  });

  it("names a cohort as the source, and what Inherit gives under a person's own setting", async () => {
    const tom = opsMock.people.find((person) => person.user_id === "sub-tom");
    if (tom === undefined) throw new Error("no Tom");
    tom.cohorts = [{ cohort_id: SPRING, name: "Spring pilot" }];
    renderOps("/people/sub-tom/features");
    expect(await screen.findByText("Nesta · in Spring pilot")).toBeInTheDocument();
    expect(accessLines()).toContain("Theory of change: on · from Spring pilot");
    expect(accessLines()).toContain("Options scoping: off · from this person");
    // Tom's own off stands; Inherit would give the cohort's on.
    await choose(userEvent.setup(), "Options scoping", "Inherit");
    expect(inheritLine("Options scoping")).toBe("Inherits Spring pilot · on");
  });

  it("saves a person's settings and clears them; the panel follows the saved state", async () => {
    const user = userEvent.setup();
    renderOps("/people/sub-mara/features");
    await screen.findByRole("group", { name: "Theory of change" });
    await choose(user, "Theory of change", "Off");
    // The panel shows the saved state, not the choice.
    expect(accessLines()).toContain("Theory of change: on · from this person");
    await user.click(screen.getByRole("button", { name: "Save features" }));
    expect(await screen.findByText("Features saved")).toBeInTheDocument();
    expect(opsMock.writes.at(-1)).toEqual({
      method: "POST",
      path: "/api/v1/ops/people/features",
      body: { user_ids: ["sub-mara"], evidence_search: null, options_scoping: null, theory_of_change: false },
    });
    await waitFor(() => expect(accessLines()).toContain("Theory of change: off · from this person"));

    await user.click(screen.getByRole("button", { name: "Clear and inherit" }));
    expect(await screen.findByText("Features cleared")).toBeInTheDocument();
    expect(opsMock.writes.at(-1)?.body).toEqual({
      user_ids: ["sub-mara"],
      evidence_search: null,
      options_scoping: null,
      theory_of_change: null,
    });
    expect(chosen("Theory of change")).toBe("Inherit");
    await waitFor(() => expect(accessLines()).toContain("Theory of change: off · from the default"));
  });

  it("tells a screen reader a feature's help and what Inherit gives", async () => {
    renderOps("/people/sub-mara/features");
    expect(
      await screen.findByRole("group", {
        name: "Evidence search",
        description: /^Find and weigh the research and policy documents on a question\. Inherits the default\s·\son$/,
      }),
    ).toBeInTheDocument();
    // Under On there is no Inherits line to read.
    expect(
      screen.getByRole("group", { name: "Theory of change", description: "Build and check a theory of change for a policy." }),
    ).toBeInTheDocument();
  });

  it("keeps a switch changed while the save runs", async () => {
    const save = holdWrites("/api/v1/ops/people/features");
    const user = userEvent.setup();
    renderOps("/people/sub-mara/features");
    await screen.findByRole("group", { name: "Theory of change" });
    await choose(user, "Theory of change", "Off");
    await user.click(screen.getByRole("button", { name: "Save features" }));
    await waitFor(() => expect(save.sent()).toBe(1));
    await choose(user, "Evidence search", "Off");

    save.release();
    expect(await screen.findByText("Features saved")).toBeInTheDocument();
    expect(chosen("Evidence search")).toBe("Off");
    expect(chosen("Theory of change")).toBe("Off");
  });

  it("shows a person's refusal, and a failed save with Try again", async () => {
    const user = userEvent.setup();
    renderOps("/people/sub-mara/features");
    await screen.findByRole("group", { name: "Theory of change" });
    answerOnce("/api/v1/ops/people/features", () =>
      json({ results: [{ user_id: "sub-mara", outcome: "failed", message: "no person sub-mara", action_id: null }] }),
    );
    await user.click(screen.getByRole("button", { name: "Save features" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No person sub-mara.");

    answerOnce("/api/v1/ops/people/features", () => apiError(500, "internal", "boom"));
    await user.click(screen.getByRole("button", { name: "Save features" }));
    const failed = await screen.findByText(/^Could not save the features\./);
    await user.click(within(failed).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Features saved")).toBeInTheDocument();
  });

  it("says when a person's features could not load", async () => {
    opsMock.override = (_method, path) =>
      path === "/api/v1/ops/features" ? apiError(500, "internal", "boom") : undefined;
    renderOps("/people/sub-mara/features");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load this person’s features. Try again");
  });

  it("a cohort's page says who it applies to and that on wins, saves, clears and shows a refusal", async () => {
    const user = userEvent.setup();
    renderOps(`/cohorts/${SPRING}/features`);
    expect(await screen.findByRole("heading", { name: "Features for Spring pilot" })).toBeInTheDocument();
    expect(
      screen.getByText(
        "Applies to everyone in Spring pilot who doesn’t have their own setting, before their organisation’s. If someone is in several cohorts with a setting, on wins.",
      ),
    ).toBeInTheDocument();
    expect(within(screen.getByRole("main")).getByRole("link", { name: "Cohorts" })).toBeInTheDocument();
    expect(inheritLine("Evidence search")).toBe("Inherits the organisation or default");
    expect(chosen("Options scoping")).toBe("On");
    expect(screen.queryByRole("region", { name: "Current access" })).toBeNull();

    answerOnce(`/api/v1/ops/cohorts/${SPRING}/features`, () =>
      apiError(422, "validation_error", "every feature needs a value"),
    );
    await user.click(screen.getByRole("button", { name: "Save features" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Every feature needs a value.");

    await choose(user, "Evidence search", "Off");
    await user.click(screen.getByRole("button", { name: "Save features" }));
    expect(await screen.findByText("Features saved")).toBeInTheDocument();
    expect(opsMock.writes.at(-1)).toEqual({
      method: "POST",
      path: `/api/v1/ops/cohorts/${SPRING}/features`,
      body: { evidence_search: false, options_scoping: true, theory_of_change: true },
    });
    await user.click(screen.getByRole("button", { name: "Clear and inherit" }));
    expect(await screen.findByText("Features cleared")).toBeInTheDocument();
    expect(opsMock.writes.at(-1)?.body).toEqual({ evidence_search: null, options_scoping: null, theory_of_change: null });
  });

  it("an organisation's page inherits the defaults, saves, clears and shows a refusal", async () => {
    const user = userEvent.setup();
    renderOps(`/organisations/${NESTA}/features`);
    expect(await screen.findByRole("heading", { name: "Features for Nesta" })).toBeInTheDocument();
    expect(
      screen.getByText("Applies to everyone in Nesta who doesn’t have their own setting or a cohort’s."),
    ).toBeInTheDocument();
    expect(inheritLine("Evidence search")).toBe("Inherits the default · on");
    expect(inheritLine("Theory of change")).toBe("Inherits the default · off");
    expect(chosen("Options scoping")).toBe("On");

    answerOnce(`/api/v1/ops/organisations/${NESTA}/features`, () => apiError(404, "not_found", "no org"));
    await user.click(screen.getByRole("button", { name: "Save features" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No org.");

    await choose(user, "Theory of change", "On");
    await user.click(screen.getByRole("button", { name: "Save features" }));
    expect(await screen.findByText("Features saved")).toBeInTheDocument();
    expect(opsMock.writes.at(-1)).toEqual({
      method: "POST",
      path: `/api/v1/ops/organisations/${NESTA}/features`,
      body: { evidence_search: null, options_scoping: true, theory_of_change: true },
    });
    await user.click(screen.getByRole("button", { name: "Clear and inherit" }));
    expect(await screen.findByText("Features cleared")).toBeInTheDocument();
    expect(opsMock.writes.at(-1)?.body).toEqual({ evidence_search: null, options_scoping: null, theory_of_change: null });
  });

  it.each([
    ["/people", "Mara Okafor", "Set quota…", "/people/sub-mara/features"],
    ["/organisations", "Nesta", "Set quota defaults…", `/organisations/${NESTA}/features`],
    ["/cohorts", "Spring pilot", "Set quota…", `/cohorts/${SPRING}/features`],
  ])("opens from Manage features… in the %s row menu, right after the quota item", async (list, name, quota, target) => {
    const user = userEvent.setup();
    const router = renderOps(list);
    await user.click(await screen.findByRole("button", { name: `Actions for ${name}` }));
    const menu = await screen.findByRole("menu", { name: `Actions for ${name}` });
    const items = within(menu).getAllByRole("menuitem").map((item) => item.textContent);
    expect(items.indexOf("Manage features…")).toBe(items.indexOf(quota) + 1);
    await user.click(within(menu).getByRole("menuitem", { name: "Manage features…" }));
    expect(await screen.findByRole("heading", { name: `Features for ${name}` })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(target);
  });
});
