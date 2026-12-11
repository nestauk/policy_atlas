import type { components } from "../api/gen/types";

/**
 * The kinds of work the system can do.
 *
 * The key is the API's stored `task.capability` value, so the label lookup
 * below works straight off `TaskOut.capability` with no translation table in
 * between. The first three are features: `/me` says, for each person, whether
 * each is on and in which order the New page lists them (ADR 0052). Mapping
 * stakeholders is not a feature; it is listed so the shape of the product
 * stays visible, and cannot run yet.
 */
const CAPABILITIES = [
  { key: "evidence_search", name: "Evidence search" },
  { key: "options_scoping", name: "Options scoping", status: "Testing" },
  { key: "theory_of_change", name: "Theory of change", status: "Testing" },
  { key: "map_stakeholders", name: "Mapping stakeholders", status: "Prototyping" },
] as const;

/**
 * What each status of unfinished work means. The What's new page and the New
 * page show these words when the reader points at a status or moves the
 * keyboard focus to it.
 */
export const STATUS_MEANING = {
  Testing: "We are testing a near-final version with users and making final changes.",
  Prototyping: "We are developing and testing an early version with a small group of users.",
  Planned: "We have decided to build this and will start soon.",
};

const LABEL_BY_KEY = new Map<string, string>(
  CAPABILITIES.map((capability) => [capability.key, capability.name]),
);

/** One of the keys the New task screen can offer. */
export type SelectableCapabilityKey = "evidence_search" | "options_scoping" | "theory_of_change";

/** One row of the New task picker. */
export type CapabilityRow = {
  key: (typeof CAPABILITIES)[number]["key"];
  name: string;
  /** Set while the capability is not final; the New page shows it as a chip. */
  status?: keyof typeof STATUS_MEANING;
  available: boolean;
};

type Feature = components["schemas"]["FeatureOut"];

/**
 * The New task picker's rows for what `/me` says about the person's features.
 *
 * A missing value never grants: with no `features` (before `/me` answers, or
 * an answer without them) only Evidence search is available, in the static
 * order. A feature key `/me` sends that this list does not know is ignored; a
 * feature this list knows that `/me` leaves out is not available and comes
 * after the ones `/me` orders. Mapping stakeholders is always last and never
 * available. The browser only shows access; the API decides it.
 *
 * Args:
 *   features: The `features` field of `/me`, in the order an operator set,
 *     or undefined when there is no answer yet.
 *
 * Returns:
 *   The four rows, each with whether it can be chosen.
 */
export function capabilityRows(features: readonly Feature[] | undefined): CapabilityRow[] {
  if (!features?.length) {
    return CAPABILITIES.map((c) => ({ ...c, available: c.key === "evidence_search" }));
  }
  const rank = (key: string) => {
    const at = features.findIndex((f) => f.key === key);
    return at < 0 ? features.length : at;
  };
  return [
    ...CAPABILITIES.filter((c) => c.key !== "map_stakeholders")
      .map((c) => ({ ...c, available: features.some((f) => f.key === c.key && f.enabled) }))
      .sort((a, b) => rank(a.key) - rank(b.key)),
    { ...CAPABILITIES[3], available: false },
  ];
}

/**
 * Whether a URL parameter names a capability a new task can be created with.
 *
 * Args:
 *   key: A raw `?capability=` value, or null when the parameter is absent.
 *   rows: The picker's rows, from `capabilityRows`.
 *
 * Returns:
 *   Whether the value is a row that can be chosen.
 */
export function isSelectableCapability(
  key: string | null | undefined,
  rows: readonly CapabilityRow[],
): key is SelectableCapabilityKey {
  return rows.some((row) => row.key === key && row.available);
}

/**
 * Human label for a capability key on list surfaces.
 *
 * `TaskOut.capability` carries the key, but the fallback
 * stays: an older client reading a newer key should show the key rather than
 * nothing, and a row with no key at all predates the capability field (an
 * Evidence search).
 */
export function capabilityLabel(key?: string | null): string {
  if (key == null) return LABEL_BY_KEY.get("evidence_search") ?? "Evidence search";
  return LABEL_BY_KEY.get(key) ?? key;
}
