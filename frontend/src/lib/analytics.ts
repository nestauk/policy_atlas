/**
 * PostHog in the browser: page views, clicks, named events and feature flags.
 *
 * PostHog starts only when the build has `VITE_POSTHOG_PROJECT_TOKEN` and
 * `VITE_POSTHOG_HOST`. Without them (unit tests, mock mode, a local run with
 * no token) each function here does nothing, and feature flags fall back to
 * their environment-variable defaults (see `capabilities.ts`).
 *
 * The guide is `docs/posthog.md`.
 */
import posthog from "posthog-js";

let started = false;

/** The deployment that this build is for: `prod`, `staging`, or `local` when
 *  the build names none. The API sends the same property with its events
 *  (`posthog_environment` in backend/src/policy_atlas/core/posthog_ai.py). */
const environment = import.meta.env.VITE_ENVIRONMENT || "local";

/**
 * Cut each web address in a value down to its path.
 *
 * The part of an address after `?` or `#` can hold content of a person's work:
 * a source title (`?source=`), a search query (`?query=`), a group label that
 * the model wrote (`?group=`). PostHog reads the address of the page by itself
 * and adds it to each event, so the cut is made on the whole event.
 *
 * Args:
 *   value: A PostHog event, or one value inside it.
 *
 * Returns:
 *   A copy in which each text value that is a web address stops before its
 *   first `?` or `#`. Other values are not changed.
 */
function withoutQueries<T>(value: T): T {
  if (typeof value === "string") {
    return (/^https?:\/\//.test(value) ? value.replace(/[?#].*$/, "") : value) as T;
  }
  if (Array.isArray(value)) return value.map(withoutQueries) as T;
  // Only plain objects: an event also holds a `Date`, which must stay as it is.
  if (value !== null && typeof value === "object" && Object.getPrototypeOf(value) === Object.prototype) {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, withoutQueries(item)])) as T;
  }
  return value;
}

/** Start PostHog. Call once, before the app renders. */
export function initAnalytics(): void {
  const token = import.meta.env.VITE_POSTHOG_PROJECT_TOKEN;
  const host = import.meta.env.VITE_POSTHOG_HOST;
  // Mock mode plays scripted data; its clicks are not real use.
  if (!token || !host || import.meta.env.VITE_MOCK === "1") return;
  posthog.init(token, {
    api_host: host,
    // A dated set of SDK defaults. This one makes each route change in the
    // single-page app send a page view; without it only the first load does.
    defaults: "2025-05-24",
    // The deployed site allows scripts from its own address only
    // (`script-src 'self'` in infra/infra/components/security_headers.py), so
    // PostHog must not fetch its add-on scripts (replay, surveys, toolbar).
    disable_external_dependency_loading: true,
    disable_session_recording: true,
    // The three options below keep the promises of the privacy notice
    // (frontend/src/views/legal/PrivacyView.tsx, sections 3 and 4).
    // No cookie and no local storage. The cost: a visitor who is not signed in
    // counts as a new person on each page load, and flags load again each time.
    persistence: "memory",
    // A click must not send the content of a person's work. The text of an
    // element and its attributes (an `aria-label`, a link address) can hold a
    // task name or a source title.
    mask_all_text: true,
    mask_all_element_attributes: true,
    // The page title holds the task name (`lib/title.tsx`), and PostHog sends
    // the title with the first page view.
    property_denylist: ["title"],
    // The address can hold a secret that the page removes only after PostHog
    // has read it: the token of an unsubscribe link, and the code and state of
    // a return from sign-in. PostHog sends "<masked>" in their place.
    mask_personal_data_properties: true,
    custom_personal_data_properties: ["token", "code", "state"],
    // The address can also hold content of a person's work, under parameter
    // names that change as the app grows. So each event loses everything
    // after the path of each address, whatever the parameter is called.
    // The same step names the deployment, so one PostHog project can tell
    // production from staging and from a developer's computer. It is done
    // here and not with `register`, which a sign-out would clear.
    before_send: (event) =>
      event && withoutQueries({ ...event, properties: { ...event.properties, environment } }),
  });
  started = true;
}

/**
 * Tie this browser's events and flags to the signed-in person.
 *
 * Args:
 *   sub: The token `sub` claim, or null when signed out. The API identifies
 *     its own events with the same value (`_identify_posthog_user` in
 *     backend/src/policy_atlas/api/auth.py), so browser and API events land
 *     on one person.
 *   email: The person's email address, when the sign-in gives one. PostHog
 *     keeps it as a property of the person and shows the person by it. The
 *     privacy notice says that we record it (PrivacyView.tsx, section 3).
 */
export function identifyUser(sub: string | null, email?: string): void {
  if (!started) return;
  if (sub) posthog.identify(sub, email ? { email } : undefined);
  // Only after a real sign-out: a reset on every anonymous page load would
  // make each visit to a public page look like a new visitor.
  else if (posthog._isIdentified()) posthog.reset();
}

/**
 * Send one named event.
 *
 * Args:
 *   event: The event name, in the API's style: `object_verb`, past tense.
 *   properties: Details to filter and break down by in PostHog.
 */
export function track(event: string, properties?: Record<string, unknown>): void {
  if (started) posthog.capture(event, properties);
}
