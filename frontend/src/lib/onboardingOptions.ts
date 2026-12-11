/**
 * Onboarding profile: the list of uses and the list of government
 * professions, in one file.
 *
 * The API stores the codes, not the labels, so a label can change here with
 * no change to stored data. The labels and their order were revised on
 * 2026-12-09, after review: the codes j1 to j7 keep the meaning that they had. The type check fails if a use or a profession has no label.
 */
import type { components } from "../api/gen/types";

export type ProfileJob = components["schemas"]["UserProfileIn"]["jobs"][number];
export type ProfileProfession = NonNullable<components["schemas"]["UserProfileIn"]["profession"]>;

/** "What will you mainly use Policy Atlas for?": the uses, in display order. */
export const JOB_LABELS: Readonly<Record<ProfileJob, string>> = {
  j3: "Check the evidence behind a policy proposal",
  j4: "Write a briefing or submission",
  j5: "Find evidence from other countries to inform policy options",
  j6: "Compare policy interventions across countries to scope policy options",
  j7: "Get up to speed on a new policy area",
  j1: "Prepare or defend a spending bid or business case",
  j2: "Review or assess a spending bid or business case",
  other: "Something else",
  not_sure: "Not sure yet",
};

/*
 * The government professions: the names and the four types on GOV.UK,
 * "Government professions" (updated 30 September 2026). Operational delivery
 * and policy are each a type with one profession.
 * https://www.gov.uk/government/publications/government-professions/government-professions
 */
const FUNCTIONAL_PROFESSIONS = {
  actuary: "Actuary",
  commercial: "Commercial",
  communications: "Communications",
  counter_fraud: "Counter Fraud",
  cyber: "Cyber",
  debt: "Debt",
  digital_and_data: "Digital and Data",
  economics: "Economics",
  finance: "Finance",
  geography: "Geography",
  grants: "Grants",
  human_resources: "Human Resources",
  internal_audit: "Internal Audit",
  legal: "Legal",
  project_delivery: "Project Delivery",
  property: "Property",
  operational_research: "Operational Research",
  risk_management: "Risk Management",
  security: "Security",
  social_research: "Social research",
  statistics: "Statistics",
} as const;
const SPECIALIST_PROFESSIONS = {
  corporate_finance: "Corporate Finance",
  intelligence_analysis: "Intelligence Analysis",
  knowledge_and_information_management: "Knowledge and Information Management",
  clinical: "Clinical",
  occupational_psychology: "Occupational Psychology",
  planning: "Planning",
  planning_inspection: "Planning Inspection",
  science_and_engineering: "Science and Engineering",
  tax: "Tax",
  veterinary: "Veterinary",
} as const;

/** "Do you belong to a government profession?": the professions, in display order. */
export const PROFESSION_LABELS: Readonly<Record<ProfileProfession, string>> = {
  // An answer, not a missing answer: the API stores the code `none`.
  none: "No profession",
  operational_delivery: "Operational delivery",
  policy: "Policy",
  ...FUNCTIONAL_PROFESSIONS,
  ...SPECIALIST_PROFESSIONS,
};

/**
 * The type of a profession, to show under its label.
 *
 * Args:
 *   profession: The profession's code.
 *
 * Returns:
 *   The type. Undefined for operational delivery and policy, which are types
 *   themselves, and for "No profession".
 */
export function professionType(profession: ProfileProfession): string | undefined {
  if (profession in FUNCTIONAL_PROFESSIONS) return "Functional profession";
  if (profession in SPECIALIST_PROFESSIONS) return "Specialist profession";
  return undefined;
}
