import { useState, type FormEvent, type ReactNode } from "react";
import { Navigate, useParams } from "react-router";

import { Button } from "../../ui/brand/Button";
import { OutlineSwitch } from "../../ui/brand/OutlineSwitch";
import { PageBackLink } from "../../ui/brand/PageHeader";
import {
  featureName,
  OpsApiError,
  sourceLabel,
  useCohortFeatures,
  useCohorts,
  useFeatures,
  useOrganisationFeatures,
  useOrganisations,
  usePeople,
  usePeopleFeatures,
  type Cohort,
  type FeatureKey,
  type FeatureSettings,
  type Organisation,
  type Person,
} from "../api";
import { facts, sentence } from "../format";
import { FailedLine, FormHeader, Loading, Panel, useRecordedToast } from "../ui";

/** The one grey sentence under each feature's name. */
const FEATURE_HELP = {
  evidence_search: "Find and weigh the research and policy documents on a question.",
  theory_of_change: "Build and check a theory of change for a policy.",
  options_scoping: "Compare policy options against a baseline.",
} satisfies Record<FeatureKey, string>;

type Choice = "inherit" | "on" | "off";

const CHOICES: ReadonlyArray<{ key: Choice; label: string }> = [
  { key: "inherit", label: "Inherit" },
  { key: "on", label: "On" },
  { key: "off", label: "Off" },
];

const choiceOf = (value: boolean | null | undefined): Choice => (value == null ? "inherit" : value ? "on" : "off");
const valueOf = (choice: Choice): boolean | null => (choice === "inherit" ? null : choice === "on");
const onOff = (value: boolean | null | undefined) => (value ? "on" : "off");

/** Where an inherited value comes from, with the value: "Inherits Nesta · on". */
const inherits = (from: string, value: boolean | null | undefined) => facts(`Inherits ${from}`, onOff(value));

const CLEARED: FeatureSettings = { evidence_search: null, options_scoping: null, theory_of_change: null };

/** The features in the server's order, keeping only the keys this page can name. */
function ordered(keys: readonly string[]): FeatureKey[] {
  return keys.filter((key): key is FeatureKey => key in FEATURE_HELP);
}

/** What a refused save says: the server's sentence, when it gave one. */
function refusal(error: unknown): string | null {
  return error instanceof OpsApiError && error.status >= 400 && error.status < 500 && error.message !== ""
    ? sentence(error.message)
    : null;
}

type Done = { onSaved: () => void; onRefused: (message: string) => void; onFailed: () => void };

/**
 * The Manage features page's frame, for a person, a cohort or an
 * organisation: the way back, the title, one line under it, one field for
 * each feature with its Inherit · On · Off switch, Clear and inherit and Save
 * features, and an optional panel beside the form.
 */
function FeaturesPage({
  back,
  title,
  line,
  keys,
  initial,
  inherited,
  save,
  aside,
}: {
  back: ReactNode;
  title: string;
  line: string;
  keys: readonly FeatureKey[];
  initial: FeatureSettings;
  /** What Inherit gives for each feature, in words. */
  inherited: (key: FeatureKey) => string;
  save: (values: FeatureSettings, done: Done) => void;
  aside?: ReactNode;
}) {
  const toast = useRecordedToast();
  const [draft, setDraft] = useState(initial);
  const [refused, setRefused] = useState<string | null>(null);
  const [failed, setFailed] = useState<(() => void) | null>(null);
  const [pending, setPending] = useState(false);

  const send = (next: FeatureSettings, summary: string) => {
    setRefused(null);
    setFailed(null);
    setPending(true);
    save(next, {
      onSaved: () => {
        setPending(false);
        setDraft(next);
        toast(summary);
      },
      onRefused: (message) => {
        setPending(false);
        setRefused(message);
      },
      onFailed: () => {
        setPending(false);
        setFailed(() => () => send(next, summary));
      },
    });
  };

  return (
    <>
      <FormHeader back={back} title={title} line={line} />
      <div className="mt-6 grid gap-8 md:grid-cols-[minmax(0,34rem)_minmax(0,22rem)]">
        <form
          onSubmit={(event: FormEvent) => {
            event.preventDefault();
            send(draft, "Features saved");
          }}
          className="flex flex-col gap-6 border border-line-2 bg-paper p-6 shadow-paper max-md:p-4"
        >
          {keys.map((key) => {
            const name = featureName(key);
            const choice = choiceOf(draft[key]);
            return (
              <div key={key} className="flex flex-col gap-1.5">
                <span className="text-body font-semibold text-navy">{name}</span>
                <span className="text-body text-grey">{FEATURE_HELP[key]}</span>
                <OutlineSwitch
                  label={name}
                  choices={CHOICES}
                  value={choice}
                  onChange={(next) => setDraft((current) => ({ ...current, [key]: valueOf(next) }))}
                />
                {choice === "inherit" && <span className="text-body text-grey">{inherited(key)}</span>}
              </div>
            );
          })}
          {refused !== null && (
            <p role="alert" className="text-body text-red">
              {refused}
            </p>
          )}
          {failed !== null && <FailedLine message="Could not save the features." onRetry={failed} />}
          <div className="flex flex-wrap items-center justify-end gap-3 pt-2">
            <Button variant="ghost" disabled={pending} onClick={() => send(CLEARED, "Features cleared")}>
              Clear and inherit
            </Button>
            <Button type="submit" disabled={pending}>
              Save features
            </Button>
          </div>
        </form>
        {aside}
      </div>
    </>
  );
}

function AccessPanel({ person }: { person: Person }) {
  return (
    <Panel title="Current access" className="self-start">
      <ul className="flex flex-col">
        {person.feature_access.map((access) => (
          <li key={access.key} className="border-t border-line py-2.5 text-meta text-ink first:border-t-0 first:pt-0">
            <span className="font-semibold text-navy">{featureName(access.key)}:</span>{" "}
            {facts(onOff(access.enabled), `from ${sourceLabel(access.source)}`)}
          </li>
        ))}
      </ul>
    </Panel>
  );
}

/**
 * What a person inherits for one feature: the server's answer when the
 * person has no setting of their own; else the first that applies of their
 * cohorts (on when any says on), their organisation and the default.
 */
function personInherits(
  person: Person,
  key: FeatureKey,
  cohorts: readonly Cohort[],
  org: Organisation | undefined,
  defaults: Map<string, boolean>,
): string {
  const access = person.feature_access.find((entry) => entry.key === key);
  if (person.features[key] == null && access !== undefined) return inherits(sourceLabel(access.source), access.enabled);
  const set = cohorts
    .filter((cohort) => person.cohorts.some((own) => own.cohort_id === cohort.cohort_id) && cohort.features[key] != null)
    .sort((a, b) => a.name.localeCompare(b.name));
  const cohort = set.find((entry) => entry.features[key] === true) ?? set[0];
  if (cohort !== undefined) return inherits(cohort.name, cohort.features[key]);
  if (org !== undefined && org.features[key] != null) return inherits(org.name, org.features[key]);
  return inherits("the default", defaults.get(key));
}

/** A person's features (`/people/:userId/features`). */
export function PersonFeaturesView() {
  const { userId = "" } = useParams();
  const people = usePeople();
  const organisations = useOrganisations();
  const cohorts = useCohorts();
  const features = useFeatures();
  const save = usePeopleFeatures();
  if (people.isPending || organisations.isPending || cohorts.isPending || features.isPending) return <Loading />;
  if (people.isError || organisations.isError || cohorts.isError || features.isError) {
    return (
      <FailedLine
        message="Could not load this person’s features."
        onRetry={() => [people, organisations, cohorts, features].forEach((read) => void read.refetch())}
      />
    );
  }
  const person = people.data.find((entry) => entry.user_id === userId);
  if (person === undefined) return <Navigate to="/people" replace />;
  const org = organisations.data.find((entry) => entry.org_id === person.organisation?.org_id);
  const defaults = new Map(features.data.features.map((feature) => [feature.key, feature.enabled]));
  return (
    <FeaturesPage
      key={person.user_id}
      back={<PageBackLink to="/people">People</PageBackLink>}
      title={`Features for ${person.display_name}`}
      line={facts(
        person.organisation?.name ?? "not enrolled",
        person.cohorts.length > 0 ? `in ${person.cohorts.map((own) => own.name).join(", ")}` : "in no cohort",
      )}
      keys={ordered(features.data.features.map((feature) => feature.key))}
      initial={person.features}
      inherited={(key) => personInherits(person, key, cohorts.data, org, defaults)}
      save={(values, done) =>
        save.mutate(
          { user_ids: [person.user_id], ...values },
          {
            onSuccess: ({ results }) =>
              results[0]?.outcome === "ok" ? done.onSaved() : done.onRefused(sentence(results[0]?.message ?? "")),
            onError: (error) => {
              const message = refusal(error);
              return message === null ? done.onFailed() : done.onRefused(message);
            },
          },
        )
      }
      aside={<AccessPanel person={person} />}
    />
  );
}

/** Save for a cohort or an organisation: their routes answer the subject, or refuse with a sentence. */
function saveSubject(mutate: (values: FeatureSettings, options: { onSuccess: () => void; onError: (error: unknown) => void }) => void) {
  return (values: FeatureSettings, done: Done) =>
    mutate(values, {
      onSuccess: done.onSaved,
      onError: (error) => {
        const message = refusal(error);
        return message === null ? done.onFailed() : done.onRefused(message);
      },
    });
}

/** An organisation's features (`/organisations/:orgId/features`). */
export function OrganisationFeaturesView() {
  const { orgId = "" } = useParams();
  const organisations = useOrganisations();
  const features = useFeatures();
  const save = useOrganisationFeatures(orgId);
  if (organisations.isPending || features.isPending) return <Loading />;
  if (organisations.isError || features.isError) {
    return (
      <FailedLine
        message="Could not load this organisation’s features."
        onRetry={() => {
          void organisations.refetch();
          void features.refetch();
        }}
      />
    );
  }
  const org = organisations.data.find((entry) => entry.org_id === orgId);
  if (org === undefined) return <Navigate to="/organisations" replace />;
  const defaults = new Map(features.data.features.map((feature) => [feature.key, feature.enabled]));
  return (
    <FeaturesPage
      key={org.org_id}
      back={<PageBackLink to="/organisations">Organisations</PageBackLink>}
      title={`Features for ${org.name}`}
      line={`Applies to everyone in ${org.name} who doesn’t have their own setting or a cohort’s.`}
      keys={ordered(features.data.features.map((feature) => feature.key))}
      initial={org.features}
      inherited={(key) => inherits("the default", defaults.get(key))}
      save={saveSubject(save.mutate)}
    />
  );
}

/** A cohort's features (`/cohorts/:cohortId/features`), between a person's own and their organisation's. */
export function CohortFeaturesView() {
  const { cohortId = "" } = useParams();
  const cohorts = useCohorts();
  const features = useFeatures();
  const save = useCohortFeatures(cohortId);
  if (cohorts.isPending || features.isPending) return <Loading />;
  if (cohorts.isError || features.isError) {
    return (
      <FailedLine
        message="Could not load this cohort’s features."
        onRetry={() => {
          void cohorts.refetch();
          void features.refetch();
        }}
      />
    );
  }
  const cohort = cohorts.data.find((entry) => entry.cohort_id === cohortId);
  if (cohort === undefined) return <Navigate to="/cohorts" replace />;
  return (
    <FeaturesPage
      key={cohort.cohort_id}
      back={<PageBackLink to="/cohorts">Cohorts</PageBackLink>}
      title={`Features for ${cohort.name}`}
      line={`Applies to everyone in ${cohort.name} who doesn’t have their own setting, before their organisation’s. If someone is in several cohorts with a setting, on wins.`}
      keys={ordered(features.data.features.map((feature) => feature.key))}
      initial={cohort.features}
      // Members can differ by organisation, so no single value is named.
      inherited={() => "Inherits the organisation or default"}
      save={saveSubject(save.mutate)}
    />
  );
}
