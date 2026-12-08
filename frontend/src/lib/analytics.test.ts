import { afterEach, expect, it, vi } from "vitest";

const posthog = vi.hoisted(() => ({ init: vi.fn(), identify: vi.fn(), reset: vi.fn(), _isIdentified: vi.fn() }));
vi.mock("posthog-js", () => ({ default: posthog }));

/** Load a new copy of the module with PostHog configured and started. */
async function startedAnalytics() {
  vi.stubEnv("VITE_POSTHOG_PROJECT_TOKEN", "phc_test");
  vi.stubEnv("VITE_POSTHOG_HOST", "https://eu.i.posthog.com");
  vi.stubEnv("VITE_MOCK", "");
  const analytics = await import("./analytics");
  analytics.initAnalytics();
  return analytics;
}

afterEach(() => {
  vi.unstubAllEnvs();
  vi.resetModules();
  vi.resetAllMocks();
});

// The privacy notice (views/legal/PrivacyView.tsx, sections 3 and 4) says that
// analytics uses no cookies or browser storage and sends no content of a
// person's work. This test fails if an option that keeps that promise goes.
it("starts PostHog with no browser storage and with click text and attributes masked", async () => {
  await startedAnalytics();

  expect(posthog.init).toHaveBeenCalledWith(
    "phc_test",
    expect.objectContaining({
      persistence: "memory",
      mask_all_text: true,
      mask_all_element_attributes: true,
    }),
  );
});

// The same promise, for what the browser library reads by itself: the page
// title (a task name) and the address (an unsubscribe token, a sign-in code).
it("starts PostHog with the page title dropped and the secrets of an address masked", async () => {
  await startedAnalytics();

  expect(posthog.init).toHaveBeenCalledWith(
    "phc_test",
    expect.objectContaining({
      property_denylist: ["title"],
      mask_personal_data_properties: true,
      custom_personal_data_properties: ["token", "code", "state"],
    }),
  );
});

// The key stays the token `sub`, the one value the API also has, so browser
// and API events land on one person. The email is a label on that person.
it("identifies a signed-in person by `sub` and adds the email address as a person property", async () => {
  const { identifyUser } = await startedAnalytics();

  identifyUser("sub-1", "ada@example.org");

  expect(posthog.identify).toHaveBeenCalledWith("sub-1", { email: "ada@example.org" });
});

it("identifies by `sub` alone when the sign-in gives no email address", async () => {
  const { identifyUser } = await startedAnalytics();

  identifyUser("sub-1");

  expect(posthog.identify).toHaveBeenCalledWith("sub-1", undefined);
});
