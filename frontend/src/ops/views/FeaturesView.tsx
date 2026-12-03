import { useId, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";

import { formatCount } from "../../lib/format";
import { Figures } from "../../lib/figures";
import { Button } from "../../ui/brand/Button";
import { StatusMark } from "../../ui/brand/Card";
import { cn } from "../../ui/brand/cn";
import { PANE_LABEL_CLASS } from "../../ui/brand/label";
import { ListEmpty } from "../../ui/brand/list/ListStates";
import { PageHeader } from "../../ui/brand/PageHeader";
import {
  featureName,
  useFeatureDefault,
  useFeatureOrder,
  useFeatures,
  type FeatureKey,
  type Features,
  type FeatureSubject,
} from "../api";
import {
  ACTIONS_TD_CLASS,
  ACTIONS_TH_CLASS,
  Dialog,
  EmptyRows,
  FailedDialog,
  FailedLine,
  FIGURE_CLASS,
  Loading,
  RowMenu,
  SearchField,
  ShowMoreFoot,
  SortTh,
  TABLE_CLASS,
  TABLE_WRAP_CLASS,
  TD_CLASS,
  TH_CLASS,
  useRecordedToast,
  useShowMore,
  useSort,
  type SortValue,
} from "../ui";

type Feature = Features["features"][number];

const KIND_WORD: Record<FeatureSubject["kind"], string> = {
  person: "Person",
  cohort: "Cohort",
  organisation: "Organisation",
};

/** Where a subject's Manage features page is. */
const MANAGE_PATH: Record<FeatureSubject["kind"], (id: string) => string> = {
  person: (id) => `/people/${id}/features`,
  cohort: (id) => `/cohorts/${id}/features`,
  organisation: (id) => `/organisations/${id}/features`,
};

/** "19 of 25": people with access out of people counted. */
const ofPeople = (feature: Feature) => `${formatCount(feature.people_with_access)} of ${formatCount(feature.people)}`;

/** A feature's state: the filled mark and "On", the empty mark and "Off", or a grey "Inherit" for no setting. */
function State({ value }: { value: boolean | null | undefined }) {
  if (value == null) return <span className="text-grey">Inherit</span>;
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap">
      <StatusMark tone={value ? "complete" : "idle"} className={cn(!value && "border border-grey bg-transparent")} />
      {value ? "On" : "Off"}
    </span>
  );
}

/** A section of the tab: its pane heading, one line under it, then its content. */
function Section({ title, line, children }: { title: string; line: string; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="mt-8">
      <h2 id={id} className={PANE_LABEL_CLASS}>
        {title}
      </h2>
      <p className="mt-1 max-w-[44em] text-body text-grey">{line}</p>
      {children}
    </section>
  );
}

/**
 * The Features tab (`/features`): each feature's default and the order of
 * the New page, then every person, cohort and organisation with a setting of
 * its own. A default changes behind a confirm; a move saves at once.
 */
export function FeaturesView() {
  const navigate = useNavigate();
  const toast = useRecordedToast();
  const features = useFeatures();
  const changeDefault = useFeatureDefault();
  const saveOrder = useFeatureOrder();
  const [query, setQuery] = useState("");
  const [changing, setChanging] = useState<Feature | null>(null);
  const [failed, setFailed] = useState<{ message: string; retry: () => void } | null>(null);
  const moving = saveOrder.isPending;

  const defaults = features.data?.features ?? [];
  // While a move saves, the order it sends; else the server's.
  const moved = moving ? saveOrder.variables : undefined;
  const ordered =
    moved === undefined ? defaults : moved.flatMap((key) => defaults.filter((feature) => feature.key === key));
  const subjects = features.data?.subjects ?? [];
  const q = query.trim().toLowerCase();
  const { sorted: rows, sort, onSort } = useSort(
    subjects.filter(
      (subject) => q === "" || [subject.name, subject.email ?? ""].some((value) => value.toLowerCase().includes(q)),
    ),
    {
      name: (subject) => subject.name,
      kind: (subject) => KIND_WORD[subject.kind],
      people: (subject) => subject.people,
      // A feature column sorts On, then Off, then no setting.
      ...Object.fromEntries(
        defaults.map((feature): [string, (subject: FeatureSubject) => SortValue] => [
          feature.key,
          (subject) => {
            const value = subject.features[feature.key as FeatureKey];
            return value == null ? null : value ? 0 : 1;
          },
        ]),
      ),
    } as Record<string, (subject: FeatureSubject) => SortValue>,
  );
  const th = { sort, onSort };
  const { setList, ...more } = useShowMore(rows, JSON.stringify([q, sort]));

  if (features.isPending) return <Loading />;

  const move = (key: string, by: -1 | 1) => {
    const keys = ordered.map((feature) => feature.key);
    const at = keys.indexOf(key);
    [keys[at], keys[at + by]] = [keys[at + by], keys[at]];
    const save = () => {
      setFailed(null);
      saveOrder.mutate(keys, {
        onSuccess: () => toast("Order saved"),
        // The row goes back: the shown order is the server's again.
        onError: () => setFailed({ message: "Could not save the order.", retry: save }),
      });
    };
    save();
  };

  const confirmDefault = (feature: Feature) => {
    const enabled = !feature.enabled;
    const name = featureName(feature.key);
    setFailed(null);
    changeDefault.mutate(
      { feature: feature.key, enabled },
      {
        onSuccess: () => {
          setChanging(null);
          toast(`${name} is ${enabled ? "on" : "off"} by default`);
        },
        onError: () => {
          setChanging(null);
          setFailed({ message: "Could not change the default.", retry: () => confirmDefault(feature) });
        },
      },
    );
  };

  return (
    <>
      <PageHeader
        title="Features"
        actions={null}
        filters={
          <p className="max-w-[44em] text-body text-grey">
            A feature is a part of Policy Atlas (eg, a capability) that is on or off for each person. Personalised
            settings for an individual overrides their cohort settings, which overrides their organisation settings,
            which overrides the defaults.
          </p>
        }
      />
      {features.isError ? (
        <div className="mt-6">
          <FailedLine message="Could not load the features." onRetry={() => void features.refetch()} />
        </div>
      ) : (
        <>
          <Section
            title="Defaults"
            line="What a person gets when no setting applies to them. The order of the rows is the order on the product’s New page."
          >
            <div className={cn(TABLE_WRAP_CLASS, "mt-3")}>
              <table className={TABLE_CLASS} aria-label="Defaults">
                <thead>
                  <tr>
                    <th className={cn(TH_CLASS, "pl-4")}>Feature</th>
                    <th className={cn(TH_CLASS, "w-32")}>Default</th>
                    <th className={cn(TH_CLASS, "w-48 text-right")}>People with access</th>
                    <th className={cn(TH_CLASS, ACTIONS_TH_CLASS)}>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {ordered.map((feature, index) => {
                    const name = featureName(feature.key);
                    return (
                      <tr key={feature.key} className="bg-paper">
                        <td className={cn(TD_CLASS, "pl-4 font-semibold text-navy")}>{name}</td>
                        <td className={TD_CLASS}>
                          <State value={feature.enabled} />
                        </td>
                        <td className={cn(TD_CLASS, FIGURE_CLASS)}>
                          <Figures text={ofPeople(feature)} />
                        </td>
                        <td className={cn(TD_CLASS, ACTIONS_TD_CLASS, "py-2 pr-2")}>
                          <RowMenu
                            label={`Actions for ${name}`}
                            items={[
                              {
                                label: feature.enabled ? "Turn off by default…" : "Turn on by default…",
                                onSelect: () => setChanging(feature),
                              },
                              ...(index > 0 ? [{ label: "Move up", disabled: moving, onSelect: () => move(feature.key, -1) }] : []),
                              ...(index < ordered.length - 1
                                ? [{ label: "Move down", disabled: moving, onSelect: () => move(feature.key, 1) }]
                                : []),
                            ]}
                          />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Section>

          <Section
            title="Settings"
            line="Every person, cohort and organisation with a setting of its own. To add one, open People, Cohorts or Organisations and choose Manage features in the row’s menu."
          >
            {subjects.length === 0 ? (
              <div className="mt-3">
                <ListEmpty label="No settings yet." frameClassName={TABLE_WRAP_CLASS}>
                  Everyone gets the defaults.
                </ListEmpty>
              </div>
            ) : (
              <>
                <div className="mt-3">
                  <SearchField placeholder="Find a person, cohort or organisation" value={query} onChange={setQuery} />
                </div>
                <div className={cn(TABLE_WRAP_CLASS, "mt-3")}>
                  <table className={TABLE_CLASS} aria-label="Settings">
                    <thead>
                      <tr>
                        <SortTh {...th} sortKey="name" label="Name" className="pl-4" />
                        <SortTh {...th} sortKey="kind" label="Kind" className="w-36" />
                        <SortTh {...th} sortKey="people" label="People" align="end" className="w-28 pr-8" />
                        {defaults.map((feature) => (
                          <SortTh key={feature.key} {...th} sortKey={feature.key} label={featureName(feature.key)} className="w-44" />
                        ))}
                        <th className={cn(TH_CLASS, ACTIONS_TH_CLASS)}>
                          <span className="sr-only">Actions</span>
                        </th>
                      </tr>
                    </thead>
                    <tbody ref={setList}>
                      {more.shown.map((subject) => (
                        <tr key={`${subject.kind}:${subject.id}`} className="bg-paper">
                          <td className={cn(TD_CLASS, "pl-4")}>
                            <span className="block truncate font-semibold text-navy">{subject.name}</span>
                            {subject.email != null && <span className="block truncate text-grey">{subject.email}</span>}
                          </td>
                          <td className={TD_CLASS}>{KIND_WORD[subject.kind]}</td>
                          <td className={cn(TD_CLASS, FIGURE_CLASS, "pr-8 tabular-nums")}>
                            {subject.people == null ? <span className="text-grey">—</span> : formatCount(subject.people)}
                          </td>
                          {defaults.map((feature) => (
                            <td key={feature.key} className={TD_CLASS}>
                              <State value={subject.features[feature.key as FeatureKey]} />
                            </td>
                          ))}
                          <td className={cn(TD_CLASS, ACTIONS_TD_CLASS, "py-2 pr-2")}>
                            <RowMenu
                              label={`Actions for ${subject.name}`}
                              items={[{ label: "Manage features…", onSelect: () => navigate(MANAGE_PATH[subject.kind](subject.id)) }]}
                            />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {rows.length === 0 && <EmptyRows label="No settings match." />}
                </div>
                <ShowMoreFoot more={more} />
              </>
            )}
          </Section>
        </>
      )}

      {changing !== null && (
        <DefaultDialog
          feature={changing}
          pending={changeDefault.isPending}
          onCancel={() => setChanging(null)}
          onConfirm={() => confirmDefault(changing)}
        />
      )}
      {failed !== null && (
        <FailedDialog
          message={failed.message}
          description="The table shows what is saved now. Try again, or close."
          onRetry={failed.retry}
          onClose={() => setFailed(null)}
        />
      )}
    </>
  );
}

/** Turn a feature on or off by default: who it reaches, and today's count from the server. */
function DefaultDialog({
  feature,
  pending,
  onCancel,
  onConfirm,
}: {
  feature: Feature;
  pending: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const name = featureName(feature.key);
  const turning = feature.enabled ? "off" : "on";
  const today = `Today ${ofPeople(feature)} people have it.`;
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onCancel()}
      title={`Turn ${turning} ${name} by default?`}
      description={
        turning === "on"
          ? `Everyone gets ${name}, unless a setting on the person, their cohort or their organisation says off. ${today}`
          : `Only people with a setting that says on keep ${name}. Their tasks stay; they cannot create new ones. ${today}`
      }
      footer={
        <>
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
          <Button disabled={pending} onClick={onConfirm}>
            {turning === "on" ? "Turn on" : "Turn off"}
          </Button>
        </>
      }
    />
  );
}
