import type { AuthApi } from "../../auth/types";
import type {
  ActionResult,
  AnnouncementDetail,
  AnnouncementDraft,
  AnnouncementKind,
  Audience,
  Cohort,
  Features,
  FeatureSettings,
  FeatureSubject,
  ImportProblem,
  ImportRow,
  InviteLink,
  Organisation,
  Person,
  RecipientPreview,
  Requests,
  SelfSignup,
} from "../api";
import { inheritedFeature, noFeatures } from "../api";
import {
  cohortFixtures,
  exampleAudience,
  featureFixtures,
  inviteLinkFixtures,
  LATE_UNSUBSCRIBER,
  NESTA,
  OPS_ME,
  organisationFixtures,
  peopleFixtures,
  requestFixtures,
  RESUBSCRIBER,
  selfSignupFixtures,
  SPRING,
  TOMAS,
  type ExamplePerson,
  type MockFeature,
} from "./fixtures";

/*
 * The ops routes in memory, for `VITE_MOCK=1` and the vitest tests. Like the
 * product's `src/mock/api.ts`, it answers at `fetch`, so the pages' own
 * client, middleware and error handling run unchanged. A test can replace
 * one answer with `opsMock.override`.
 */

interface OpsMockState {
  people: Person[];
  organisations: Organisation[];
  cohorts: Cohort[];
  /** The features in their saved order, each with its default and fixed counts. */
  features: MockFeature[];
  requests: Requests;
  /** The people the announcement routes choose from (the annex's 82). */
  example: ExamplePerson[];
  /** Sent announcements, newest first, as the detail route answers them (counts are worked out on reading). */
  announcements: Array<Omit<AnnouncementDetail, "counts" | "suppression_unreadable">>;
  /**
   * The 409 `recipients_changed` trigger: when true, the next send finds
   * the list changed (Kwame Osei subscribes again and one other Nesta person
   * unsubscribes, so a product update to Nesta still reaches the same number
   * of people) and answers 409 once. Off after a reset; a test sets it, and
   * `?mock=list-changes` in the address sets it in the browser.
   */
  listChangesOnNextSend: boolean;
  /** Drafts every operator sees, as the draft routes answer them. */
  drafts: AnnouncementDraft[];
  /**
   * The 409 `draft_changed` trigger: the next save finds that another
   * operator (Ana Ruiz) saved the draft first. `?mock=draft-changed`.
   */
  draftChangesOnNextSave: boolean;
  /** The 409 `draft_gone` trigger: the next send from a draft finds it gone. `?mock=draft-gone`. */
  draftGoneOnNextSend: boolean;
  /** The 404 trigger for a save: the next save finds the draft deleted by someone else. `?mock=draft-gone-on-save`. */
  draftGoneOnNextSave: boolean;
  inviteLinks: InviteLink[];
  /** The Self-signup page: the switch and the listed domains. */
  selfSignup: SelfSignup;
  /** Answer before the in-memory routes; return undefined to fall through. */
  override?: (method: string, path: string, body: unknown) => Response | undefined;
  /** Every write the pages sent, in order. */
  writes: Array<{ method: string; path: string; body: unknown }>;
}

export const opsMock: OpsMockState = {
  people: [],
  organisations: [],
  cohorts: [],
  features: [],
  requests: requestFixtures(),
  example: [],
  announcements: [],
  listChangesOnNextSend: false,
  drafts: [],
  draftChangesOnNextSave: false,
  draftGoneOnNextSend: false,
  draftGoneOnNextSave: false,
  inviteLinks: [],
  selfSignup: selfSignupFixtures(),
  writes: [],
};

/** Put the fixtures back and forget overrides and writes. */
export function resetOpsMock() {
  opsMock.people = peopleFixtures();
  opsMock.organisations = organisationFixtures();
  opsMock.cohorts = cohortFixtures();
  opsMock.features = featureFixtures();
  opsMock.requests = requestFixtures();
  opsMock.example = exampleAudience();
  opsMock.announcements = announcementFixtures();
  opsMock.listChangesOnNextSend = false;
  opsMock.drafts = draftFixtures();
  opsMock.draftChangesOnNextSave = false;
  opsMock.draftGoneOnNextSend = false;
  opsMock.draftGoneOnNextSave = false;
  opsMock.inviteLinks = inviteLinkFixtures();
  opsMock.selfSignup = selfSignupFixtures();
  opsMock.override = undefined;
  opsMock.writes = [];
}

export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export function apiError(status: number, code: string, message: string, details?: unknown): Response {
  return json({ error: { code, message, ...(details !== undefined && { details }) } }, status);
}

let nextId = 1;
const newId = () => `00000000-0000-4000-8000-${String(nextId++).padStart(12, "0")}`;

function person(userId: string): Person | undefined {
  return opsMock.people.find((entry) => entry.user_id === userId);
}

function orgRef(orgId: string) {
  const org = opsMock.organisations.find((entry) => entry.org_id === orgId);
  return org === undefined ? undefined : { org_id: org.org_id, name: org.name };
}

function bulk(ids: string[], run: (subject: Person) => ActionResult["outcome"] | string) {
  return json({
    results: ids.map((userId): ActionResult => {
      const subject = person(userId);
      if (subject === undefined) {
        return { user_id: userId, outcome: "failed", message: `no person ${userId}`, action_id: newId() };
      }
      const outcome = run(subject);
      if (outcome === "too_soon") {
        return { user_id: userId, outcome, message: "an invitation was sent recently", action_id: null };
      }
      if (outcome !== "ok") return { user_id: userId, outcome: "failed", message: outcome, action_id: newId() };
      return { user_id: userId, outcome: "ok", message: `done for ${subject.email ?? userId}`, action_id: newId() };
    }),
  });
}

/* Announcements: the recipient rules, the record and the routes, in memory. */

type Stored = OpsMockState["announcements"][number];
type Reason = NonNullable<RecipientPreview["recipients"][number]["reason"]>;

/** Like the server: the first reason that applies, or null when the person gets the email. */
function leftOutReason(
  person: { deactivated: boolean; email: string | null; signedIn: boolean; unsubscribed: boolean },
  kind: AnnouncementKind,
): Reason | null {
  if (person.deactivated) return "deactivated";
  if (person.email == null) return "no_email";
  if (kind === "product_update" && !person.signedIn) return "not_signed_in";
  if (kind === "product_update" && person.unsubscribed) return "unsubscribed";
  return null;
}

/** A short stand-in for the server's SHA-256 over the list. */
function fingerprint(lines: string[]): string {
  let hash = 0;
  for (const char of lines.join("\n")) hash = (Math.imul(hash, 31) + char.charCodeAt(0)) | 0;
  return `fp-${(hash >>> 0).toString(16)}`;
}

/**
 * The recipients route's answer: the example people the audience names,
 * and any person from the People list chosen by name.
 */
function preview(kind: AnnouncementKind, audience: Audience): RecipientPreview {
  const cohorts = audience.cohort_ids ?? [];
  const orgs = audience.org_ids ?? [];
  const users = audience.user_ids ?? [];
  const candidates = opsMock.example
    .filter(
      (person) =>
        audience.everyone ||
        (person.spring && cohorts.includes(SPRING)) ||
        (person.nesta && orgs.includes(NESTA)) ||
        users.includes(person.user_id),
    )
    .map((person) => ({ ...person, signedIn: true as boolean, email: person.email as string | null }));
  for (const userId of users) {
    const own = opsMock.people.find((entry) => entry.user_id === userId);
    if (own === undefined || candidates.some((person) => person.user_id === userId)) continue;
    candidates.push({
      user_id: own.user_id,
      name: own.display_name,
      email: own.email ?? null,
      organisation: own.organisation?.name ?? "",
      spring: false,
      nesta: false,
      deactivated: own.deactivated_at != null,
      unsubscribed: false,
      signedIn: own.first_signed_in_at != null,
    });
  }
  const recipients = candidates
    .map((person) => {
      const reason = leftOutReason(person, kind);
      return {
        user_id: person.user_id,
        name: person.name,
        email: person.email,
        organisation: person.organisation || null,
        status: reason === null ? ("pending" as const) : ("left_out" as const),
        reason,
      };
    })
    .sort((a, b) => a.user_id.localeCompare(b.user_id));
  const leftOut: Record<string, number> = {};
  for (const person of recipients) if (person.reason !== null) leftOut[person.reason] = (leftOut[person.reason] ?? 0) + 1;
  return {
    chosen: recipients.length,
    will_get: recipients.filter((person) => person.status === "pending").length,
    left_out: leftOut,
    recipients,
    fingerprint: fingerprint(recipients.map((p) => `${p.user_id}|${p.email ?? ""}|${p.status}|${p.reason ?? ""}`)),
  };
}

/** The audience in words, as the server writes it: "Everyone", or the names and "N people". */
function audienceSummary(audience: Audience): string {
  if (audience.everyone) return "Everyone";
  const parts = [
    ...(audience.cohort_ids ?? []).map((id) => opsMock.cohorts.find((entry) => entry.cohort_id === id)?.name ?? id),
    ...(audience.org_ids ?? []).map((id) => opsMock.organisations.find((entry) => entry.org_id === id)?.name ?? id),
  ];
  const people = new Set(audience.user_ids ?? []).size;
  if (people > 0) parts.push(`${people} ${people === 1 ? "person" : "people"}`);
  return parts.join(", ");
}

/** The field rules the server applies to a message, as its 422 `invalid_message` answer naming the field. */
function messageRule(body: Record<string, unknown>): Response | null {
  const text = (key: string) => (typeof body[key] === "string" ? (body[key] as string) : "");
  const broken = (field: string, message: string) => apiError(422, "invalid_message", message, { field });
  if (text("subject").trim() === "") return broken("subject", "the subject is empty");
  if (text("body").trim() === "") return broken("body", "the message is empty");
  if ((text("button_label") === "") !== (text("button_url") === "")) {
    return broken("button_label", "a button needs both its words and its link");
  }
  if (text("button_url") !== "" && !text("button_url").startsWith("https://")) {
    return broken("button_url", "the button link must start with https://");
  }
  if ((text("image_url") === "") !== (text("image_alt") === "")) {
    return broken("image_alt", "a picture needs both its address and its description");
  }
  return null;
}

/** A sent announcement as stored: every recipient sent, but `failed` people, with the code the mail service gave. */
function sentAnnouncement(
  fields: Pick<Stored, "subject" | "kind" | "body" | "button_label" | "button_url" | "image_url" | "image_alt">,
  audience: Audience,
  sentBy: string,
  createdAt: string,
  failed: Record<string, string> = {},
): Stored {
  const built = preview(fields.kind, audience);
  return {
    ...fields,
    announcement_id: newId(),
    audience_summary: audienceSummary(audience),
    sent_by_name: sentBy,
    created_at: createdAt,
    recipients: built.recipients
      .map((person) => {
        const code = failed[person.user_id];
        return person.status === "left_out"
          ? { ...person, overlay: null }
          : { ...person, status: code === undefined ? ("sent" as const) : ("failed" as const), reason: code ?? null, overlay: null };
      })
      .sort((a, b) => a.name.localeCompare(b.name)),
  };
}

const EXAMPLE_AUDIENCE: Audience = { everyone: false, cohort_ids: [SPRING], org_ids: [NESTA], user_ids: [TOMAS] };

/** The two people whose email the mail service turns down on every send, with its code. */
const FAILED_RECIPIENTS: Record<string, string> = { "sub-imogen": "MessageRejected", "sub-dev": "Throttling" };

/** The signed-in ops person's display name, as the server stores it on a send. */
const myName = () => opsMock.people.find((person) => person.user_id === OPS_ME)?.display_name ?? "";

/** The list's three sent announcements (the annex's scene 1), newest first. */
function announcementFixtures(): Stored[] {
  const day = 24 * 60 * 60 * 1000;
  const iso = (msAgo: number) => new Date(Date.now() - msAgo).toISOString();
  const me = myName();
  const none = { button_label: null, button_url: null, image_url: null, image_alt: null };
  return [
    sentAnnouncement(
      {
        subject: "What's new: theory of change maps",
        kind: "product_update",
        body:
          "You can now build a theory of change in Policy Atlas.\n\n" +
          "- Start from a short description, or import a picture of a map you already have\n" +
          "- Check each link in the map against the evidence\n" +
          "- Download the map to edit it in draw.io\n\n" +
          "Reply to this email if you have questions.",
        button_label: "Open Policy Atlas",
        button_url: "https://policyatlas.example",
        image_url: "https://policyatlas.example/email-images/theory-of-change.png",
        image_alt: "A theory of change map with five linked boxes",
      },
      EXAMPLE_AUDIENCE,
      me,
      iso(2 * day),
      FAILED_RECIPIENTS,
    ),
    sentAnnouncement(
      { subject: "Your pilot starts on Monday", kind: "service_notice", body: "Your pilot starts on Monday.", ...none },
      { everyone: false, cohort_ids: [SPRING], org_ids: [], user_ids: [] },
      "Ana Ruiz",
      iso(13 * day),
    ),
    sentAnnouncement(
      {
        subject: "Sign-in now needs an authenticator app",
        kind: "service_notice",
        body: "From Monday, signing in needs an authenticator app.",
        ...none,
      },
      { everyone: true, cohort_ids: [], org_ids: [], user_ids: [] },
      me,
      iso(17 * day),
    ),
  ];
}

function withCounts(stored: Stored): AnnouncementDetail {
  const counts = { pending: 0, sending: 0, sent: 0, failed: 0, left_out: 0 };
  for (const person of stored.recipients) counts[person.status] += 1;
  return { ...stored, counts, suppression_unreadable: false };
}

/** Two drafts by different operators: one with a cohort chosen, one not started. */
function draftFixtures(): AnnouncementDraft[] {
  const hoursAgo = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString();
  const empty = { body: "", button_label: "", button_url: "", image_url: "", image_alt: "" };
  return [
    {
      ...empty,
      draft_id: "00000000-0000-4000-8000-0000000000d1",
      subject: "Spring pilot: week two",
      kind: "product_update",
      body: "This week you can **share a map** with your team.\n\n- Open a map\n- Choose *Share*",
      audience: { everyone: false, cohort_ids: [SPRING], org_ids: [], user_ids: [] },
      updated_by_name: "Ana Ruiz",
      updated_at: hoursAgo(2),
      version: 3,
    },
    {
      ...empty,
      draft_id: "00000000-0000-4000-8000-0000000000d2",
      subject: "",
      kind: "service_notice",
      audience: { everyone: true, cohort_ids: [], org_ids: [], user_ids: [] },
      updated_by_name: null,
      updated_at: hoursAgo(30),
      version: 1,
    },
  ];
}

/** A draft's fields from a create or save body; a field left out is saved empty, as on the server. */
function draftFields(body: Record<string, unknown>) {
  const text = (key: string) => (typeof body[key] === "string" ? (body[key] as string) : "");
  const audience = (body.audience as AnnouncementDraft["audience"] | undefined) ?? { everyone: false };
  return {
    kind: (body.kind as AnnouncementKind) ?? "product_update",
    subject: text("subject"),
    body: text("body"),
    button_label: text("button_label"),
    button_url: text("button_url"),
    image_url: text("image_url"),
    image_alt: text("image_alt"),
    audience: {
      everyone: audience.everyone,
      cohort_ids: audience.cohort_ids ?? [],
      org_ids: audience.org_ids ?? [],
      user_ids: audience.user_ids ?? [],
    },
  };
}

/** The 409 a save, a send or a delete gets when the draft moved past the version it carries. */
function draftChanged({ updated_by_name, updated_at, version }: AnnouncementDraft): Response {
  return apiError(409, "draft_changed", "someone else saved this draft", { updated_by_name, updated_at, version });
}

/** The `draftChangesOnNextSave` trigger: another operator (Ana Ruiz) saves the draft first. */
function anotherOperatorSaves(stored: AnnouncementDraft) {
  if (!opsMock.draftChangesOnNextSave) return;
  opsMock.draftChangesOnNextSave = false;
  Object.assign(stored, {
    body: `${stored.body}\n\nAna's edit.`,
    updated_by_name: "Ana Ruiz",
    updated_at: new Date().toISOString(),
    version: stored.version + 1,
  });
}

function draftRoute(method: string, path: string, body: Record<string, unknown>, query: URLSearchParams): Response | undefined {
  const now = new Date().toISOString();
  if (path === "/api/v1/ops/announcement-drafts") {
    if (method === "GET") {
      const items = [...opsMock.drafts]
        .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
        .map(({ draft_id, subject, kind, updated_by_name, updated_at }) => ({ draft_id, subject, kind, updated_by_name, updated_at }));
      return json(items);
    }
    if (method === "POST") {
      const draft: AnnouncementDraft = { ...draftFields(body), draft_id: newId(), updated_by_name: myName(), updated_at: now, version: 1 };
      opsMock.drafts.push(draft);
      return json(draft, 201);
    }
  }
  const one = /^\/api\/v1\/ops\/announcement-drafts\/([^/]+)$/.exec(path);
  if (one === null) return undefined;
  if (method === "PUT" && opsMock.draftGoneOnNextSave) {
    opsMock.draftGoneOnNextSave = false;
    opsMock.drafts = opsMock.drafts.filter((draft) => draft.draft_id !== one[1]);
  }
  const at = opsMock.drafts.findIndex((draft) => draft.draft_id === one[1]);
  if (at === -1) return apiError(404, "not_found", "resource not found");
  const stored = opsMock.drafts[at];
  if (method === "GET") return json(stored);
  if (method === "DELETE") {
    if (Number(query.get("version")) !== stored.version) return draftChanged(stored);
    opsMock.drafts.splice(at, 1);
    return new Response(null, { status: 204 });
  }
  if (method === "PUT") {
    anotherOperatorSaves(stored);
    if (body.version !== stored.version) return draftChanged(stored);
    Object.assign(stored, draftFields(body), { updated_by_name: myName(), updated_at: now, version: stored.version + 1 });
    return json(stored);
  }
  return undefined;
}

function announcementRoute(method: string, path: string, body: Record<string, unknown>, query: URLSearchParams): Response | undefined {
  const draft = draftRoute(method, path, body, query);
  if (draft !== undefined) return draft;
  if (method === "GET" && path === "/api/v1/ops/announcements") {
    return json({
      items: opsMock.announcements.map((stored) => {
        const { announcement_id, subject, kind, audience_summary, sent_by_name, created_at, counts } = withCounts(stored);
        return { announcement_id, subject, kind, audience_summary, sent_by_name, created_at, counts };
      }),
      from_address: "Policy Atlas <updates@mock.example>",
    });
  }
  if (method === "POST" && path === "/api/v1/ops/announcements/recipients") {
    return json(preview(body.kind as AnnouncementKind, body.audience as Audience));
  }
  if (method === "POST" && path === "/api/v1/ops/announcements/test") {
    return messageRule(body) ?? new Response(null, { status: 204 });
  }
  if (method === "POST" && path === "/api/v1/ops/announcement-images") {
    const data = String(body.data_base64 ?? "");
    if ((data.length * 3) / 4 > 1024 * 1024) return apiError(422, "upload_size", "The picture must be under 1 MB.");
    const suffix = body.content_type === "image/png" ? "png" : "jpg";
    return json({ url: `https://policyatlas.example/email-images/${newId()}.${suffix}` }, 201);
  }
  if (method === "POST" && path === "/api/v1/ops/announcements") {
    const kind = body.kind as AnnouncementKind;
    const audience = body.audience as Audience;
    const rule = messageRule(body);
    if (rule !== null) return rule;
    if (opsMock.listChangesOnNextSend) {
      opsMock.listChangesOnNextSend = false;
      for (const person of opsMock.example) {
        if (person.user_id === RESUBSCRIBER) person.unsubscribed = false;
        if (person.user_id === LATE_UNSUBSCRIBER) person.unsubscribed = true;
      }
    }
    const now = preview(kind, audience);
    if (now.fingerprint !== body.fingerprint) {
      return apiError(409, "recipients_changed", "the list of recipients changed", now);
    }
    // A send from a draft deletes it; a draft already sent or deleted stops the send.
    // An older version than the stored one stops it too, as a save would.
    if (typeof body.draft_id === "string") {
      if (opsMock.draftGoneOnNextSend) {
        opsMock.draftGoneOnNextSend = false;
        opsMock.drafts = opsMock.drafts.filter((entry) => entry.draft_id !== body.draft_id);
      }
      const sentDraft = opsMock.drafts.find((entry) => entry.draft_id === body.draft_id);
      if (sentDraft === undefined) return apiError(409, "draft_gone", "the draft was already sent or deleted", null);
      if (body.draft_version !== sentDraft.version) return draftChanged(sentDraft);
      opsMock.drafts = opsMock.drafts.filter((entry) => entry.draft_id !== body.draft_id);
    }
    const text = (key: string) => (typeof body[key] === "string" && body[key] !== "" ? (body[key] as string) : null);
    const stored = sentAnnouncement(
      {
        subject: String(body.subject),
        kind,
        body: String(body.body),
        button_label: text("button_label"),
        button_url: text("button_url"),
        image_url: text("image_url"),
        image_alt: text("image_alt"),
      },
      audience,
      myName(),
      new Date().toISOString(),
      FAILED_RECIPIENTS,
    );
    opsMock.announcements = [stored, ...opsMock.announcements];
    return json({ announcement_id: stored.announcement_id }, 201);
  }
  const one = /^\/api\/v1\/ops\/announcements\/([^/]+)(\/retry)?$/.exec(path);
  if (one !== null) {
    const stored = opsMock.announcements.find((entry) => entry.announcement_id === one[1]);
    if (stored === undefined) return apiError(404, "not_found", "resource not found");
    if (method === "GET" && one[2] === undefined) return json(withCounts(stored));
    if (method === "POST" && one[2] !== undefined) {
      // The retry sends the failed rows again and the rows still waiting; here they go through at once.
      stored.recipients = stored.recipients.map((person) =>
        person.status === "failed" || person.status === "pending" ? { ...person, status: "sent" as const, reason: null } : person,
      );
      return new Response(null, { status: 202 });
    }
  }
  return undefined;
}

/* Features: the access rule, the Features page's answer and the six routes, in memory. */

/**
 * Like the server's rule: the person's own setting, then their cohorts' (on
 * when any says on; the first by name gives the source), then their
 * organisation's, then the default.
 */
function accessOf(subject: Person): Person["feature_access"] {
  const org = opsMock.organisations.find((entry) => entry.org_id === subject.organisation?.org_id);
  return opsMock.features.map(({ key, enabled }) => {
    const own = subject.features[key];
    if (own != null) return { key, enabled: own, source: { kind: "person" } };
    return { key, ...inheritedFeature(subject, key, opsMock.cohorts, org, enabled) };
  });
}

function featuresOut(): Features {
  const hasSetting = (features: FeatureSettings) => Object.values(features).some((value) => value != null);
  const byName = <T extends { name: string }>(rows: T[]) => [...rows].sort((a, b) => a.name.localeCompare(b.name));
  const subjects: FeatureSubject[] = [
    ...byName(opsMock.organisations.filter((org) => hasSetting(org.features))).map((org) => ({
      kind: "organisation" as const,
      id: org.org_id,
      name: org.name,
      email: null,
      people: org.people,
      features: org.features,
    })),
    ...byName(opsMock.cohorts.filter((cohort) => hasSetting(cohort.features))).map((cohort) => ({
      kind: "cohort" as const,
      id: cohort.cohort_id,
      name: cohort.name,
      email: null,
      people: cohort.people,
      features: cohort.features,
    })),
    ...[...opsMock.people]
      .filter((subject) => hasSetting(subject.features))
      .sort((a, b) => a.display_name.localeCompare(b.display_name))
      .map((subject) => ({
        kind: "person" as const,
        id: subject.user_id,
        name: subject.display_name,
        email: subject.email ?? null,
        people: null,
        features: subject.features,
      })),
  ];
  return {
    features: opsMock.features.map(({ key, enabled, people, whenOn, whenOff }) => ({
      key,
      enabled,
      people,
      people_with_access: enabled ? whenOn : whenOff,
    })),
    subjects,
  };
}

function featureRoute(method: string, path: string, body: Record<string, unknown>): Response | undefined {
  if (method === "GET" && path === "/api/v1/ops/features") return json(featuresOut());
  if (method !== "POST") return undefined;
  const byDefault = /^\/api\/v1\/ops\/features\/([^/]+)\/default$/.exec(path);
  if (byDefault !== null) {
    const feature = opsMock.features.find((entry) => entry.key === byDefault[1]);
    if (feature === undefined) return apiError(404, "not_found", "resource not found");
    feature.enabled = body.enabled as boolean;
    return json(featuresOut());
  }
  if (path === "/api/v1/ops/features/order") {
    opsMock.features = (body.features as string[]).map((key) => opsMock.features.find((entry) => entry.key === key) as MockFeature);
    return json(featuresOut());
  }
  const subject = /^\/api\/v1\/ops\/(people|cohorts|organisations)(?:\/([^/]+))?\/features$/.exec(path);
  if (subject === null) return undefined;
  const { user_ids = [], ...settings } = body as FeatureSettings & { user_ids?: string[] };
  if (subject[1] === "people") {
    return bulk(user_ids, (target) => {
      target.features = settings;
      return "ok";
    });
  }
  const list: Array<Cohort | Organisation> = subject[1] === "cohorts" ? opsMock.cohorts : opsMock.organisations;
  const target = list.find((entry) => ("cohort_id" in entry ? entry.cohort_id : entry.org_id) === subject[2]);
  if (target === undefined) return apiError(404, "not_found", "resource not found");
  target.features = settings;
  return json(target);
}

const DAY_MS = 24 * 60 * 60 * 1000;

/** A link's state, worked out when read, as the server does. */
function linkState(link: InviteLink): InviteLink["state"] {
  if (link.revoked_at != null) return "revoked";
  if (Date.parse(link.expires_at) <= Date.now()) return "expired";
  return link.uses >= link.max_uses ? "full" : "active";
}

/** The limits' refusal; a value not sent (an edit's) is not checked. */
function limitsRefusal(maxUses: number | undefined, expiresAt: string | undefined): string | null {
  if (maxUses !== undefined && !(maxUses >= 1 && maxUses <= 1000)) return "Maximum uses must be from 1 to 1,000.";
  const end = expiresAt === undefined ? undefined : Date.parse(expiresAt);
  if (end !== undefined && !(end > Date.now() && end <= Date.now() + 91 * DAY_MS)) {
    return "Choose a date in the next 90 days.";
  }
  return null;
}

function domainsRefusal(domains: string[]): string | null {
  if (domains.length === 0) return "Enter at least one domain.";
  if (domains.length > 10) return "A link can have at most 10 domains.";
  const bad = domains.findIndex((domain) => !/^[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(domain));
  if (bad >= 0) return `Line ${bad + 1}: enter a domain such as nesta.org.uk, with no @.`;
  const lower = domains.map((domain) => domain.toLowerCase());
  return new Set(lower).size < lower.length ? "This domain is on the list twice." : null;
}

/** One CSV line's values: commas split, double quotes hold commas. */
function csvValues(line: string): string[] {
  return [...line.matchAll(/(?:^|,)("(?:[^"]|"")*"|[^,]*)/g)].map((match) =>
    match[1].startsWith('"') ? match[1].slice(1, -1).replace(/""/g, '"') : match[1].trim(),
  );
}

/** The file check, roughly as the server does it: enough for the pages' states. */
function checkPeopleFile(csv: string): { rows: ImportRow[]; errors: ImportProblem[] } {
  if (csv.includes(String.fromCharCode(0xfffd))) {
    return { rows: [], errors: [{ line: null, message: "This file is not saved as UTF-8. Save it as CSV UTF-8 and choose it again." }] };
  }
  const lines = csv.replace(new RegExp(`^${String.fromCharCode(0xfeff)}`), "").split(/\r?\n/);
  const header = csvValues(lines[0] ?? "").map((value) => value.toLowerCase());
  const emailAt = header.indexOf("email");
  const nameAt = header.indexOf("name");
  if (emailAt < 0 || nameAt < 0 || header.length !== 2) {
    return { rows: [], errors: [{ line: null, message: "The file needs the columns email and name." }] };
  }
  const rows: ImportRow[] = [];
  const errors: ImportProblem[] = [];
  const seen = new Map<string, number>();
  lines.slice(1).forEach((text, index) => {
    const line = index + 2;
    if (text.trim() === "") return;
    const values = csvValues(text);
    const email = (values[emailAt] ?? "").toLowerCase();
    const name = values[nameAt] ?? "";
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) errors.push({ line, message: "this is not an email address." });
    else if (seen.has(email)) errors.push({ line, message: `this email is already on line ${seen.get(email)}.` });
    else if (name === "") errors.push({ line, message: "a name is required." });
    else rows.push({ line, email, display_name: name });
    if (!seen.has(email)) seen.set(email, line);
  });
  if (rows.length + errors.length > 500) errors.push({ line: null, message: "A file can hold at most 500 people." });
  return { rows, errors };
}

function route(method: string, path: string, body: Record<string, unknown>, query = new URLSearchParams()): Response {
  const announcement = announcementRoute(method, path, body, query);
  if (announcement !== undefined) return announcement;
  const feature = featureRoute(method, path, body);
  if (feature !== undefined) return feature;
  const ids = (body.user_ids as string[] | undefined) ?? [];
  const now = new Date().toISOString();

  if (method === "GET" && path === "/api/v1/ops/people") {
    return json(opsMock.people.map((subject) => ({ ...subject, feature_access: accessOf(subject) })));
  }
  if (method === "GET" && path === "/api/v1/ops/organisations") return json(opsMock.organisations);
  if (method === "GET" && path === "/api/v1/ops/requests") {
    // Like the server: only requests still waiting for a decision, and the
    // rejected ones when asked.
    const rejected = query.get("rejected") === "true";
    return json({
      ...opsMock.requests,
      items: opsMock.requests.items.filter(
        (item) => item.status !== "invited" && (rejected || item.status !== "rejected"),
      ),
    });
  }
  const rejectPath = /^\/api\/v1\/ops\/requests\/([^/]+)\/reject$/.exec(path);
  if (rejectPath !== null && method === "POST") {
    const target = opsMock.requests.items.find((item) => item.entry_id === rejectPath[1]);
    if (target === undefined) return apiError(404, "not_found", "resource not found");
    target.status = "rejected";
    target.rejected_at = now;
    return new Response(null, { status: 204 });
  }
  if (method === "GET" && path === "/api/v1/ops/cohorts") return json(opsMock.cohorts);

  const cohortQuota = /^\/api\/v1\/ops\/cohorts\/([^/]+)\/quota$/.exec(path);
  if (cohortQuota !== null && method === "POST") {
    const target = opsMock.cohorts.find((entry) => entry.cohort_id === cohortQuota[1]);
    if (target === undefined) return apiError(404, "not_found", "resource not found");
    target.task_quota_per_year = (body.task_quota_per_year as number | null) ?? null;
    target.runs_per_user = (body.runs_per_user as number | null) ?? null;
    return json(target);
  }

  const cohortPath = /^\/api\/v1\/ops\/cohorts(?:\/([^/]+))?$/.exec(path);
  if (cohortPath !== null && method === "POST") {
    const name = String(body.name).trim();
    const id = cohortPath[1];
    if (opsMock.cohorts.some((entry) => entry.name.toLowerCase() === name.toLowerCase() && entry.cohort_id !== id)) {
      return apiError(409, "ops_refused", `a cohort named '${name}' already exists`);
    }
    const existing = opsMock.cohorts.find((entry) => entry.cohort_id === id);
    if (id !== undefined && existing === undefined) return apiError(404, "not_found", "resource not found");
    const saved: Cohort = {
      cohort_id: id ?? newId(),
      created_at: existing?.created_at ?? now,
      people: existing?.people ?? 0,
      name,
      description: (body.description as string | null) ?? null,
      starts_on: (body.starts_on as string | null) ?? null,
      ends_on: (body.ends_on as string | null) ?? null,
      links: (body.links as string[] | undefined) ?? [],
      features: existing?.features ?? noFeatures(),
    };
    opsMock.cohorts = [...opsMock.cohorts.filter((entry) => entry.cohort_id !== saved.cohort_id), saved].sort((a, b) =>
      a.name.localeCompare(b.name),
    );
    for (const subject of opsMock.people) {
      subject.cohorts = subject.cohorts.map((own) => (own.cohort_id === saved.cohort_id ? { cohort_id: own.cohort_id, name } : own));
    }
    return json(saved, id === undefined ? 201 : 200);
  }
  if (cohortPath !== null && method === "DELETE" && cohortPath[1] !== undefined) {
    const id = cohortPath[1];
    if (!opsMock.cohorts.some((entry) => entry.cohort_id === id)) return apiError(404, "not_found", "resource not found");
    opsMock.cohorts = opsMock.cohorts.filter((entry) => entry.cohort_id !== id);
    for (const subject of opsMock.people) subject.cohorts = subject.cohorts.filter((own) => own.cohort_id !== id);
    return new Response(null, { status: 204 });
  }
  if (method === "POST" && (path === "/api/v1/ops/people/cohort-add" || path === "/api/v1/ops/people/cohort-remove")) {
    const target = opsMock.cohorts.find((entry) => entry.cohort_id === body.cohort_id);
    if (target === undefined) return apiError(404, "not_found", "resource not found");
    const adding = path.endsWith("cohort-add");
    const response = bulk(ids, (subject) => {
      const inIt = subject.cohorts.some((own) => own.cohort_id === target.cohort_id);
      if (adding && !inIt) subject.cohorts = [...subject.cohorts, { cohort_id: target.cohort_id, name: target.name }];
      if (!adding) subject.cohorts = subject.cohorts.filter((own) => own.cohort_id !== target.cohort_id);
      return "ok";
    });
    target.people = opsMock.people.filter((subject) => subject.cohorts.some((own) => own.cohort_id === target.cohort_id)).length;
    return response;
  }

  if (method === "POST" && path === "/api/v1/ops/people") {
    const email = String(body.email).toLowerCase();
    const existing = opsMock.people.find((entry) => entry.email === email);
    const org = orgRef(String(body.org_id));
    if (org === undefined) return apiError(404, "not_found", "resource not found");
    if (existing?.organisation != null && existing.organisation.org_id !== org.org_id) {
      return apiError(
        409,
        "enrolled_elsewhere",
        `${email} is already in ${existing.organisation.name}. Nothing was written. Move them from the People list (\`user enrol\`).`,
      );
    }
    const cohorts = ((body.cohort_ids as string[] | undefined) ?? []).map((id) =>
      opsMock.cohorts.find((entry) => entry.cohort_id === id),
    );
    if (cohorts.some((cohort) => cohort === undefined)) return apiError(404, "not_found", "resource not found");
    const join = (subject: Person) => {
      for (const cohort of cohorts as Cohort[]) {
        if (subject.cohorts.some((own) => own.cohort_id === cohort.cohort_id)) continue;
        subject.cohorts = [...subject.cohorts, { cohort_id: cohort.cohort_id, name: cohort.name }];
        cohort.people += 1;
      }
    };
    if (existing?.deactivated_at != null) {
      // A file run sends `reactivate: false` and is refused; the one-person form turns them back on.
      if (body.reactivate === false) {
        return apiError(409, "deactivated", `${email} is deactivated. Nothing was written. Reactivate them on People first.`);
      }
      existing.deactivated_at = null;
      existing.organisation = org;
      join(existing);
      return json({ person: { ...existing, feature_access: accessOf(existing) }, invitation_sent: false, reactivated: true }, 201);
    }
    if (existing !== undefined) {
      existing.organisation = org;
      join(existing);
      return json({ person: { ...existing, feature_access: accessOf(existing) }, invitation_sent: false }, 201);
    }
    const created: Person = {
      user_id: `sub-${newId()}`,
      display_name: String(body.display_name),
      email,
      organisation: org,
      is_admin: false,
      is_ops: false,
      created_at: now,
      invited_at: now,
      task_quota_per_year: null,
      runs_per_user: null,
      tasks_this_year: 0,
      limits: { task_quota_per_year: 50, runs_per_user: 3, task_quota_from: { kind: "default" }, runs_from: { kind: "default" } },
      cohorts: [],
      features: noFeatures(),
      feature_access: [],
    };
    join(created);
    opsMock.people.push(created);
    return json({ person: { ...created, feature_access: accessOf(created) }, invitation_sent: true }, 201);
  }
  if (method === "POST" && path === "/api/v1/ops/people/import-check") return json(checkPeopleFile(String(body.csv)));

  if (path === "/api/v1/ops/self-signup") {
    if (method === "POST") opsMock.selfSignup.enabled = Boolean(body.enabled);
    return json(opsMock.selfSignup);
  }
  if (method === "POST" && path === "/api/v1/ops/self-signup/domains") {
    const domain = String(body.domain).toLowerCase();
    const org = orgRef(String(body.org_id));
    if (org === undefined) return apiError(404, "not_found", "resource not found");
    if (!/^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(domain)) {
      return apiError(409, "ops_refused", "domain must be a name such as nesta.org.uk, with no spaces and no @");
    }
    if (opsMock.selfSignup.domains.some((entry) => entry.domain === domain)) {
      return apiError(409, "ops_refused", `domain ${domain} already belongs to an organisation`);
    }
    // As the server: a new domain starts off.
    opsMock.selfSignup.domains.push({ domain, organisation: org, enabled: false, waiting: 0 });
    opsMock.selfSignup.domains.sort((a, b) => a.domain.localeCompare(b.domain));
    opsMock.organisations.find((entry) => entry.org_id === org.org_id)?.domains.push(domain);
    return json(opsMock.selfSignup, 201);
  }
  const signupDomainPath = /^\/api\/v1\/ops\/self-signup\/domains\/([^/]+)$/.exec(path);
  if (signupDomainPath !== null && (method === "POST" || method === "DELETE")) {
    const name = decodeURIComponent(signupDomainPath[1]);
    const listed = opsMock.selfSignup.domains.find((entry) => entry.domain === name);
    if (listed === undefined) return apiError(404, "not_found", "resource not found");
    if (method === "POST") {
      listed.enabled = Boolean(body.enabled);
    } else {
      opsMock.selfSignup.domains = opsMock.selfSignup.domains.filter((entry) => entry !== listed);
      const org = opsMock.organisations.find((entry) => entry.org_id === listed.organisation.org_id);
      if (org !== undefined) org.domains = org.domains.filter((entry) => entry !== name);
    }
    return json(opsMock.selfSignup);
  }

  if (method === "GET" && path === "/api/v1/ops/invite-links") {
    return json(opsMock.inviteLinks.map((link) => ({ ...link, state: linkState(link) })));
  }
  if (method === "POST" && path === "/api/v1/ops/invite-links") {
    const refusal =
      domainsRefusal(body.allowed_domains as string[]) ??
      limitsRefusal(Number(body.max_uses), String(body.expires_at));
    if (refusal !== null) return apiError(409, "ops_refused", refusal);
    const org = orgRef(String(body.org_id));
    if (org === undefined) return apiError(404, "not_found", "resource not found");
    const code = "K7Q2-M9XD-3FHP";
    const created: InviteLink = {
      invite_link_id: newId(),
      label: String(body.label),
      organisation: org,
      cohorts: ((body.cohort_ids as string[] | undefined) ?? []).flatMap((id) =>
        opsMock.cohorts.filter((entry) => entry.cohort_id === id).map(({ cohort_id, name }) => ({ cohort_id, name })),
      ),
      allowed_domains: (body.allowed_domains as string[]).map((domain) => domain.toLowerCase()),
      max_uses: Number(body.max_uses),
      uses: 0,
      expires_at: String(body.expires_at),
      revoked_at: null,
      created_at: now,
      state: "active",
      url: `https://policy-atlas.example/#invite=${code}`,
    };
    opsMock.inviteLinks.push(created);
    return json(created, 201);
  }
  const linkPath = /^\/api\/v1\/ops\/invite-links\/([^/]+)(\/revoke)?$/.exec(path);
  if (method === "POST" && linkPath !== null) {
    const link = opsMock.inviteLinks.find((entry) => entry.invite_link_id === linkPath[1]);
    if (link === undefined) return apiError(404, "not_found", "resource not found");
    if (link.revoked_at != null) return apiError(409, "ops_refused", "A revoked link cannot be changed.");
    if (linkPath[2] !== undefined) {
      link.revoked_at = now;
    } else {
      // As the route: only the values sent change; a body with none is refused.
      const label = body.label == null ? undefined : String(body.label);
      const maxUses = body.max_uses == null ? undefined : Number(body.max_uses);
      const expiresAt = body.expires_at == null ? undefined : String(body.expires_at);
      if (label === undefined && maxUses === undefined && expiresAt === undefined) {
        return apiError(422, "validation_error", "send at least one of label, max_uses, expires_at");
      }
      const refusal =
        maxUses !== undefined && maxUses < link.uses
          ? `This link already has ${link.uses} uses. The maximum cannot be lower.`
          : limitsRefusal(maxUses, expiresAt);
      if (refusal !== null) return apiError(409, "ops_refused", refusal);
      Object.assign(link, {
        label: label ?? link.label,
        max_uses: maxUses ?? link.max_uses,
        expires_at: expiresAt ?? link.expires_at,
      });
    }
    return json({ ...link, state: linkState(link) });
  }

  if (method === "POST" && path === "/api/v1/ops/people/enrol") {
    const org = orgRef(String(body.org_id));
    return bulk(ids, (subject) => {
      subject.organisation = org;
      return "ok";
    });
  }
  if (method === "POST" && path === "/api/v1/ops/people/de-enrol") {
    return bulk(ids, (subject) => {
      subject.organisation = null;
      subject.is_admin = false;
      subject.is_ops = false;
      return "ok";
    });
  }
  if (method === "POST" && path === "/api/v1/ops/people/deactivate") {
    return bulk(ids, (subject) => {
      subject.deactivated_at = subject.deactivated_at ?? now;
      subject.is_admin = false;
      subject.is_ops = false;
      return "ok";
    });
  }
  if (method === "POST" && path === "/api/v1/ops/people/reactivate") {
    return bulk(ids, (subject) => {
      subject.deactivated_at = null;
      return "ok";
    });
  }
  if (method === "POST" && path === "/api/v1/ops/people/resend") {
    const cooling = (subject: Person | undefined) =>
      subject?.invited_at != null && Date.now() - Date.parse(subject.invited_at) < 3600_000;
    // As the route does: every subject cooling down is a 429, not a list of skips.
    if (ids.every((userId) => cooling(person(userId)))) {
      return apiError(429, "resend_cooldown", "an invitation was sent recently");
    }
    return bulk(ids, (subject) => {
      if (cooling(subject)) return "too_soon";
      if (subject.email == null) return "no address to send to";
      subject.invited_at = now;
      return "ok";
    });
  }
  if (method === "POST" && path === "/api/v1/ops/people/quota") {
    return bulk(ids, (subject) => {
      subject.task_quota_per_year = (body.task_quota_per_year as number | null) ?? null;
      subject.runs_per_user = (body.runs_per_user as number | null) ?? null;
      return "ok";
    });
  }

  if (method === "POST" && path === "/api/v1/ops/organisations") {
    const name = String(body.name).trim();
    if (opsMock.organisations.some((org) => org.name.toLowerCase() === name.toLowerCase())) {
      return apiError(409, "ops_refused", `an organisation named '${name}' already exists`);
    }
    const created: Organisation = {
      org_id: newId(),
      name,
      created_at: now,
      people: 0,
      task_quota_per_year: null,
      runs_per_user: null,
      domains: [],
      features: noFeatures(),
    };
    opsMock.organisations.push(created);
    return json(created, 201);
  }
  const orgPath = /^\/api\/v1\/ops\/organisations\/([^/]+)$/.exec(path);
  if (method === "DELETE" && orgPath !== null) {
    const org = opsMock.organisations.find((entry) => entry.org_id === orgPath[1]);
    if (org === undefined) return apiError(404, "not_found", "resource not found");
    const people = opsMock.people.filter((entry) => entry.organisation?.org_id === org.org_id).length;
    // As the server: a revoked link nobody used goes with the organisation.
    const links = opsMock.inviteLinks.filter(
      (link) => link.organisation.org_id === org.org_id && (link.revoked_at == null || link.uses > 0),
    ).length;
    const left = (
      [
        [people, "person", "people"],
        [org.domains.length, "domain", "domains"],
        [links, "invite link", "invite links"],
      ] as const
    ).flatMap(([count, one, many]) => (count > 0 ? [`${count} ${count === 1 ? one : many}`] : []));
    if (left.length > 0) {
      const listed = left.length === 1 ? left[0] : `${left.slice(0, -1).join(", ")} and ${left.at(-1)}`;
      return apiError(409, "ops_refused", `${org.name} still has ${listed}. Nothing was deleted.`);
    }
    opsMock.organisations = opsMock.organisations.filter((entry) => entry !== org);
    return new Response(null, { status: 204 });
  }
  const quota = /^\/api\/v1\/ops\/organisations\/([^/]+)\/quota$/.exec(path);
  if (method === "POST" && quota !== null) {
    const org = opsMock.organisations.find((entry) => entry.org_id === quota[1]);
    if (org === undefined) return apiError(404, "not_found", "resource not found");
    org.task_quota_per_year = (body.task_quota_per_year as number | null) ?? null;
    org.runs_per_user = (body.runs_per_user as number | null) ?? null;
    return json(org);
  }

  const approve = /^\/api\/v1\/ops\/requests\/([^/]+)\/approve$/.exec(path);
  if (method === "POST" && approve !== null) {
    const entry = opsMock.requests.items.find((item) => item.entry_id === approve[1]);
    const org = orgRef(String(body.org_id));
    if (entry === undefined || org === undefined) return apiError(404, "not_found", "resource not found");
    entry.status = "invited";
    entry.account_created_at = now;
    entry.rejected_at = null;
    return json(entry);
  }
  const requestPath = /^\/api\/v1\/ops\/requests\/([^/]+)$/.exec(path);
  if (method === "DELETE" && requestPath !== null) {
    const entry = opsMock.requests.items.find((item) => item.entry_id === requestPath[1]);
    if (entry === undefined) return apiError(404, "not_found", "resource not found");
    if (entry.status !== "rejected") return apiError(409, "ops_refused", "only a rejected request can be deleted");
    opsMock.requests.items = opsMock.requests.items.filter((item) => item !== entry);
    return new Response(null, { status: 204 });
  }

  return apiError(404, "not_found", "resource not found");
}

/** Answer one ops request from memory. */
export async function opsMockFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const request = input instanceof Request ? input : new Request(input, init);
  const url = new URL(request.url);
  const path = url.pathname;
  const text = request.method === "GET" ? "" : await request.clone().text();
  const body = (text === "" ? {} : JSON.parse(text)) as Record<string, unknown>;
  if (request.method !== "GET") opsMock.writes.push({ method: request.method, path, body });
  return opsMock.override?.(request.method, path, body) ?? route(request.method, path, body, url.searchParams);
}

/** A signed-in ops person, for the mock and the tests. */
export const mockOpsAuth: AuthApi = {
  getAccessToken: async () => "mock-ops-token",
  signIn: () => undefined,
  signOut: () => undefined,
  onUnauthenticated: () => undefined,
  user: { sub: OPS_ME },
  status: "authenticated",
};

/**
 * Answer `/api/v1/ops/*` from memory in the browser (`VITE_MOCK=1`). Add
 * `?mock=forbidden` to the address to see the page a person without the ops
 * role sees, or `?mock=list-changes` to have the first announcement sent
 * find its list changed (the confirm dialog's 409). `?mock=draft-changed`
 * has the next draft save find another operator's newer version, and
 * `?mock=draft-gone` has the next send from a draft find it gone;
 * `?mock=draft-gone-on-save` has the next draft save find it gone.
 */
export function installOpsMock() {
  resetOpsMock();
  const mock = new URLSearchParams(window.location.search).get("mock");
  if (mock === "forbidden") {
    opsMock.override = () => apiError(403, "forbidden", "your account does not have the ops role");
  }
  opsMock.listChangesOnNextSend = mock === "list-changes";
  opsMock.draftChangesOnNextSave = mock === "draft-changed";
  opsMock.draftGoneOnNextSend = mock === "draft-gone";
  opsMock.draftGoneOnNextSave = mock === "draft-gone-on-save";
  (globalThis as typeof globalThis & { __policyAtlasMockAuth?: AuthApi }).__policyAtlasMockAuth = mockOpsAuth;
  const realFetch = globalThis.fetch.bind(globalThis);
  globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(input instanceof Request ? input.url : input.toString(), window.location.origin);
    return url.pathname.startsWith("/api/v1/ops/") ? opsMockFetch(input, init) : realFetch(input, init);
  }) as typeof fetch;
}
