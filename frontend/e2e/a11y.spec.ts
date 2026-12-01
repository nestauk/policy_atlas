import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { MOCK_SIGNED_OUT_KEY } from "../src/mock/api";
import { MOCK_TASK_ID, mockCheckIn, mockTask } from "../src/mock/fixtures";

/**
 * Automated accessibility checks (task 067): axe-core against the landing
 * page and the report view, for the WCAG 2.0, 2.1 and 2.2 level A and AA
 * rules. Runs in mock mode with the journey suite.
 *
 * axe finds only what a rule engine can decide from the rendered page: a
 * missing name, a wrong role, a contrast ratio. It finds a minority of real
 * problems. It does not test keyboard order, focus movement, what a screen
 * reader says, zoom, reflow or forced colours: the manual list in
 * docs/tasks/067-accessibility is still needed.
 */
const WCAG_A_AND_AA = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

/**
 * axe's landmark rules. They are best practice, not WCAG-tagged, so the tag
 * run above leaves them out: one main, a banner and a content info region at
 * the top level, no two landmarks alike, and all content inside a landmark
 * (DESIGN.md, The Page Structure Rule).
 */
const LANDMARK_RULES = [
  "region",
  "landmark-one-main",
  "landmark-no-duplicate-main",
  "landmark-no-duplicate-banner",
  "landmark-no-duplicate-contentinfo",
  "landmark-main-is-top-level",
  "landmark-banner-is-top-level",
  "landmark-contentinfo-is-top-level",
  "landmark-unique",
];

/** The violations axe finds on the page, reduced to what a failure message needs. */
async function violations(page: Page, rules?: string[]) {
  const builder = new AxeBuilder({ page });
  const results = await (rules === undefined ? builder.withTags(WCAG_A_AND_AA) : builder.withRules(rules)).analyze();
  // The run is real: rules were applied and some passed.
  expect(results.passes.length).toBeGreaterThan(0);
  return results.violations.map((violation) => ({
    rule: violation.id,
    impact: violation.impact,
    help: violation.help,
    where: violation.nodes.map((node) => node.target.join(" ")),
  }));
}

const SUGGESTED_OPTION_LABEL = (mockCheckIn.options ?? []).find((option) => option.suggested)?.label;
if (!SUGGESTED_OPTION_LABEL) throw new Error("fixture check-in has no suggested option");

test.describe("accessibility (axe, WCAG 2.2 A and AA)", () => {
  test("the landing page", async ({ page }) => {
    // The mock session starts signed in unless this flag is set first.
    await page.addInitScript((key) => sessionStorage.setItem(key, "1"), MOCK_SIGNED_OUT_KEY);
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Create policy plans you can trust" })).toBeVisible();
    // Open the request form's errors too, so their markup is checked.
    await page.getByRole("button", { name: "Submit" }).click();
    await expect(page.getByLabel("Email")).toBeFocused();

    expect(await violations(page)).toEqual([]);
    expect(await violations(page, LANDMARK_RULES)).toEqual([]);
  });

  test("the report view", async ({ page }) => {
    test.setTimeout(90_000);
    await page.goto("/");
    await page.getByRole("link", { name: mockTask.name }).click();
    await page.getByRole("button", { name: "Start the search" }).click();
    await page.getByRole("radio", { name: new RegExp(`^${SUGGESTED_OPTION_LABEL}`) }).click({ timeout: 15_000 });
    await page
      .getByRole("region", { name: "Analysis run" })
      .getByRole("link", { name: "Read it →" })
      .click({ timeout: 40_000 });
    await expect(page).toHaveURL(new RegExp(`/tasks/${MOCK_TASK_ID}/result$`));
    await expect(page.getByRole("heading", { level: 1, name: mockTask.question ?? "" })).toBeVisible();
    // The committed report, not the live one: its download control is there.
    await expect(page.getByRole("button", { name: /Download/ }).first()).toBeVisible({ timeout: 15_000 });

    expect(await violations(page)).toEqual([]);
    expect(await violations(page, LANDMARK_RULES)).toEqual([]);
  });

  // The shells write the banner, the navs and the footer once, so one page
  // of each layout stands for the rest: a list page, the New page, a task
  // page (the Agent workspace) and the not-found state.
  for (const [name, path] of [
    ["the task list", "/"],
    ["the New page", "/new"],
    ["the Agent tab", `/tasks/${MOCK_TASK_ID}`],
    ["a page that is not found", "/no-such-page"],
  ]) {
    test(`landmarks on ${name}`, async ({ page }) => {
      await page.goto(path);
      await expect(page.getByRole("main")).toHaveCount(1);
      await expect(page.getByRole("banner")).toHaveCount(1);
      // The Agent tab hides its footer until the conversation is at its end.
      // A footer inside <main> has no content info role, hidden or not.
      await expect(page.getByRole("contentinfo", { includeHidden: true })).toHaveCount(1);
      expect(await violations(page, LANDMARK_RULES)).toEqual([]);
    });
  }

  // 1280 by 1024 at 400% zoom is 320 by 256 CSS pixels (WCAG 1.4.10 Reflow).
  // The navigation and the tab bar are taller than that, so a task page that
  // locked itself to the viewport showed no content at all.
  test("a task page scrolls to its content in a 320 by 256 viewport", async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 256 });
    await page.goto(`/tasks/${MOCK_TASK_ID}`);
    const composer = page.getByLabel("Message the Task Agent");
    await expect(composer).toBeAttached();
    expect(await page.evaluate(() => document.documentElement.scrollHeight > window.innerHeight)).toBe(true);
    await composer.scrollIntoViewIfNeeded();
    await expect(composer).toBeInViewport();
  });

  // WCAG 2.4.11 Focus Not Obscured. History's day heading is sticky from the
  // md width up. Firefox and Safari bring a control focused with Shift+Tab to
  // the pane's top edge, where the heading sits. Chromium centres it, so key
  // presses in this suite would never show the problem: the test puts each
  // control at that edge itself.
  test("a History control at the pane's top edge is clear of the sticky day heading", async ({ page }) => {
    // Tall enough for the task page to lock to the viewport, so the pane scrolls.
    await page.setViewportSize({ width: 1280, height: 520 });
    // The run's steps open at once, not over 200 ms.
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/");
    await page.getByRole("link", { name: mockTask.name }).click();
    await page.getByRole("button", { name: "Start the search" }).click();
    await expect(page.getByRole("radio", { name: new RegExp(`^${SUGGESTED_OPTION_LABEL}`) })).toBeVisible({ timeout: 15_000 });
    await page.getByRole("navigation", { name: "Task" }).getByRole("link", { name: "History", exact: true }).click();
    const main = page.getByRole("main");
    await main.getByRole("button", { name: "Show steps" }).first().click();
    await expect(main.getByRole("button", { name: "Hide steps" })).toBeVisible();

    const result = await main.evaluate((root) => {
      let pane: Element | null = root;
      while (pane !== null && !(/(auto|scroll)/.test(getComputedStyle(pane).overflowY) && pane.scrollHeight > pane.clientHeight)) {
        pane = pane.parentElement;
      }
      if (pane === null) return { atEdge: 0, covered: ["no scrolling pane"] };
      const paneTop = pane.getBoundingClientRect().top;
      const stops = [...root.querySelectorAll<HTMLElement>("a[href], button:not([disabled])")].filter((el) => el.tabIndex >= 0);
      let atEdge = 0;
      const covered: string[] = [];
      for (const el of stops) {
        el.scrollIntoView({ block: "start" });
        const box = el.getBoundingClientRect();
        // Only a control that the pane could bring to its top edge is a test of the heading.
        if (box.top - paneTop > 60) continue;
        atEdge += 1;
        const onTop = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        if (onTop === null || !el.contains(onTop)) covered.push(el.textContent ?? "");
      }
      return { atEdge, covered };
    });
    expect(result.atEdge).toBeGreaterThan(0);
    expect(result.covered).toEqual([]);
  });
});
