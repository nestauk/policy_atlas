import createClient from "openapi-fetch";

import type { AuthApi } from "../auth/types";
import { noteServerRelease } from "../lib/release";
import { createAuthMiddleware } from "./authMiddleware";
import { noteResponse } from "./networkBlocked";
import type { paths } from "./gen/types";

/** Default API base: same-origin. The generated `paths` already carry the
 * full `/api/v1/...` prefix, so the base is "" — the Vite dev proxy matches
 * `/api` and forwards to the backend. `VITE_API_BASE_URL` overrides for a
 * cross-origin API host. */
const DEFAULT_BASE_URL = "";

/**
 * Return the base URL shared by generated API calls and raw stream requests.
 *
 * Returns:
 *   The configured API origin, or the same-origin empty base.
 */
export function apiBaseUrl(): string {
  return import.meta.env.VITE_API_BASE_URL ?? DEFAULT_BASE_URL;
}

/**
 * Build a typed `openapi-fetch` client with the auth middleware wired in —
 * every request carries `Authorization: Bearer <token>` from `auth`, and a
 * 401 triggers exactly one silent-refresh-then-retry before surfacing.
 *
 * @param auth - The active `AuthApi` (from `useAuth()`).
 * @param baseUrl - API base URL. Defaults to `VITE_API_BASE_URL`, falling
 *   back to same-origin ("") in its absence.
 */
export function createAuthedApiClient(
  auth: AuthApi,
  baseUrl: string = apiBaseUrl(),
) {
  const client = createClient<paths>({ baseUrl });
  client.use(createAuthMiddleware(auth));
  client.use({
    onResponse({ response }) {
      noteServerRelease(response.headers.get("X-Release"));
      if (response.status !== 429) {
        noteResponse(response.status, undefined);
        return undefined;
      }
      // A 429's body says whether it is the API's own refusal or the firewall's block.
      return response
        .clone()
        .json()
        .then((body: { error?: { code?: unknown } } | null) => body?.error?.code)
        .catch(() => undefined)
        .then((code) => {
          noteResponse(429, typeof code === "string" ? code : undefined);
          return undefined;
        });
    },
  });
  return client;
}
