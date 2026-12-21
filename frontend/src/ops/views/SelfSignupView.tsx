import { useState, type FormEvent } from "react";

import { formatCount } from "../../lib/format";
import { Figures } from "../../lib/figures";
import { Button } from "../../ui/brand/Button";
import { StatusMark } from "../../ui/brand/Card";
import { cn } from "../../ui/brand/cn";
import { PageBackLink, PageHeader, PagePrimary } from "../../ui/brand/PageHeader";
import { OpsApiError, unwrap, useOpsAction, useOrganisations, useSelfSignup, type SelfSignup } from "../api";
import { sentence } from "../format";
import {
  ACTIONS_TD_CLASS,
  ACTIONS_TH_CLASS,
  CHOOSE_ORGANISATION,
  DANGER_CLASS,
  Dialog,
  EmptyRows,
  FailedLine,
  Field,
  FIGURE_CLASS,
  INPUT_CLASS,
  Loading,
  OnOff,
  OrganisationSelect,
  RowMenu,
  TABLE_CLASS,
  TABLE_WRAP_CLASS,
  TD_CLASS,
  TH_CLASS,
  useRecordedToast,
} from "../ui";

type Domain = SelfSignup["domains"][number];

/** Where focus goes back to when a dialog closes. */
const ADD_DOMAIN_ID = "add-signup-domain";
const SWITCH_ID = "self-signup-switch";
const domainMenuId = (domain: string) => `signup-domain-menu-${domain}`;

/** The words of a refused or failed save. */
function failure(error: unknown): string {
  return error instanceof OpsApiError && error.status === 409 && error.message !== ""
    ? sentence(error.message)
    : "Could not save the change. Try again.";
}

/** "3 requests", "1 request". */
const requests = (count: number) => `${formatCount(count)} ${count === 1 ? "request" : "requests"}`;

/** A change the operator must confirm: its words, and the write it makes. */
type Change = {
  title: string;
  description: string;
  action: string;
  danger?: boolean;
  done: string;
  focusId: string;
  run: (client: Parameters<Parameters<typeof useOpsAction>[0]>[0]) => Promise<unknown>;
};

/** What turning the whole sweep on or off does, for the confirm dialog. */
function switchChange(signup: SelfSignup): Change {
  const turnOn = !signup.enabled;
  const waiting = signup.domains.filter((domain) => domain.enabled).reduce((sum, domain) => sum + domain.waiting, 0);
  return {
    title: turnOn ? "Turn on self-signup?" : "Turn off self-signup?",
    description: turnOn
      ? `People from a domain that is on, or with a valid invite link, get an account without approval. ${requests(waiting)} already waiting from those domains ${waiting === 1 ? "gets" : "get"} an account too, at most ${formatCount(signup.max_per_hour)} accounts each hour.`
      : "No one gets an account without approval, not even with an invite link. Every request waits on the Waitlist page until someone approves or rejects it.",
    action: turnOn ? "Turn on" : "Turn off",
    done: `Self-signup is ${turnOn ? "on" : "off"}`,
    focusId: SWITCH_ID,
    run: (client) => unwrap(client.POST("/api/v1/ops/self-signup", { body: { enabled: turnOn } })),
  };
}

/** What turning one domain on or off does. */
function domainChange(domain: Domain, signup: SelfSignup): Change {
  const turnOn = !domain.enabled;
  const path = { params: { path: { domain: domain.domain } } };
  return {
    title: `Turn ${turnOn ? "on" : "off"} ${domain.domain}?`,
    description: turnOn
      ? `Every address at ${domain.domain} that requests access gets an account in ${domain.organisation.name} without approval. ${requests(domain.waiting)} already waiting ${domain.waiting === 1 ? "gets" : "get"} an account too${signup.enabled ? "" : ", once self-signup is on"}.`
      : `Requests from ${domain.domain} wait on the Waitlist page until someone approves or rejects them. The accounts already made stay. An invite link for this domain still works.`,
    action: turnOn ? "Turn on" : "Turn off",
    done: `${domain.domain} is ${turnOn ? "on" : "off"}`,
    focusId: domainMenuId(domain.domain),
    run: (client) => unwrap(client.POST("/api/v1/ops/self-signup/domains/{domain}", { ...path, body: { enabled: turnOn } })),
  };
}

/** What removing one domain does. */
function removeChange(domain: Domain): Change {
  return {
    title: `Remove ${domain.domain}?`,
    description: `Requests from ${domain.domain} wait on the Waitlist page until someone approves or rejects them. The accounts already made stay in ${domain.organisation.name}.`,
    action: "Remove domain",
    danger: true,
    done: `Removed ${domain.domain}`,
    focusId: domainMenuId(domain.domain),
    run: (client) =>
      unwrap(client.DELETE("/api/v1/ops/self-signup/domains/{domain}", { params: { path: { domain: domain.domain } } })),
  };
}

/** Self-signup: the switch for the whole sweep, and the email domains it serves. */
export function SelfSignupView() {
  const signup = useSelfSignup();
  const [adding, setAdding] = useState(false);
  const [change, setChange] = useState<Change | null>(null);

  if (signup.isPending) return <Loading />;
  const data = signup.data;

  return (
    <>
      <PageHeader
        context={<PageBackLink to="/people">People</PageBackLink>}
        title="Self-signup"
        actions={
          <PagePrimary id={ADD_DOMAIN_ID} onClick={() => setAdding(true)}>
            Add domain
          </PagePrimary>
        }
        filters={
          <p className="max-w-[44em] text-body text-grey">
            With self-signup on, a person who requests access from an email domain on this list gets an account in
            the domain’s organisation without approval. An invite link does the same for a smaller group.
          </p>
        }
      />
      <div className="mt-6">
        {data === undefined ? (
          <FailedLine message="Could not load self-signup." onRetry={() => void signup.refetch()} />
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border border-line bg-paper px-4 py-3">
              <StatusMark
                tone={data.enabled ? "complete" : "idle"}
                className={cn(!data.enabled && "border border-grey bg-transparent")}
              />
              <p className="min-w-0 flex-1 text-body text-ink">
                {data.enabled ? (
                  <>
                    Self-signup is on. It creates at most <Figures text={formatCount(data.max_per_hour)} /> accounts
                    each hour.
                  </>
                ) : (
                  "Self-signup is off. No one gets an account without approval, even from a domain that is on."
                )}
              </p>
              <Button id={SWITCH_ID} variant="outline" onClick={() => setChange(switchChange(data))}>
                {data.enabled ? "Turn off…" : "Turn on…"}
              </Button>
            </div>
            <div className={cn(TABLE_WRAP_CLASS, "mt-6")}>
              <table className={TABLE_CLASS} aria-label="Self-signup domains">
                <thead>
                  <tr>
                    <th className={cn(TH_CLASS, "pl-4")}>Email domain</th>
                    <th className={cn(TH_CLASS, "w-56")}>Organisation</th>
                    <th className={cn(TH_CLASS, "w-40 pr-8 text-right")}>Requests waiting</th>
                    <th className={cn(TH_CLASS, "w-28")}>Status</th>
                    <th className={cn(TH_CLASS, ACTIONS_TH_CLASS)}>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.domains.map((domain) => (
                    <tr key={domain.domain} className="bg-paper">
                      <td className={cn(TD_CLASS, "truncate pl-4 font-semibold text-navy")} title={domain.domain}>
                        {domain.domain}
                      </td>
                      <td className={cn(TD_CLASS, "truncate")} title={domain.organisation.name}>
                        {domain.organisation.name}
                      </td>
                      <td className={cn(TD_CLASS, FIGURE_CLASS, "pr-8")}>
                        <Figures text={formatCount(domain.waiting)} />
                      </td>
                      <td className={TD_CLASS}>
                        <OnOff value={domain.enabled} />
                      </td>
                      <td className={cn(TD_CLASS, ACTIONS_TD_CLASS, "py-2 pr-2")}>
                        <RowMenu
                          id={domainMenuId(domain.domain)}
                          label={`Actions for ${domain.domain}`}
                          items={[
                            {
                              label: domain.enabled ? "Turn off…" : "Turn on…",
                              onSelect: () => setChange(domainChange(domain, data)),
                            },
                            { label: "Remove…", onSelect: () => setChange(removeChange(domain)) },
                          ]}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {data.domains.length === 0 && <EmptyRows label="No domains yet." />}
            </div>
          </>
        )}
      </div>

      {adding && <AddDialog onClose={() => setAdding(false)} />}
      {change !== null && <ChangeDialog change={change} onClose={() => setChange(null)} />}
    </>
  );
}

/** Confirm one change, make it, and say so. */
function ChangeDialog({ change, onClose }: { change: Change; onClose: () => void }) {
  const toast = useRecordedToast();
  const [error, setError] = useState<string | null>(null);
  const save = useOpsAction<void, unknown>((client) => change.run(client));
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={change.title}
      description={change.description}
      // A removed domain's row is gone, so focus falls back to the page's primary.
      returnFocus={() => document.getElementById(change.focusId) ?? document.getElementById(ADD_DOMAIN_ID)}
      footer={
        <>
          <ErrorLine message={error} />
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            className={change.danger ? DANGER_CLASS : undefined}
            disabled={save.isPending}
            onClick={() =>
              save.mutate(undefined, {
                onSuccess: () => {
                  toast(change.done);
                  onClose();
                },
                onError: (failed) => setError(failure(failed)),
              })
            }
          >
            {change.action}
          </Button>
        </>
      }
    />
  );
}

/** A refused or failed save, over the dialog's buttons. */
function ErrorLine({ message }: { message: string | null }) {
  return message === null ? null : (
    <p id="signup-refusal" role="alert" className="w-full text-body text-red">
      {message}
    </p>
  );
}

/** List a domain for an organisation. It starts off. */
function AddDialog({ onClose }: { onClose: () => void }) {
  const toast = useRecordedToast();
  const organisations = useOrganisations();
  const [domain, setDomain] = useState("");
  const [orgId, setOrgId] = useState("");
  const [orgMissing, setOrgMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const add = useOpsAction((client, body: { domain: string; org_id: string }) =>
    unwrap(client.POST("/api/v1/ops/self-signup/domains", { body })),
  );

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (orgId === "") {
      setOrgMissing(true);
      document.getElementById("signup-org")?.focus();
      return;
    }
    setError(null);
    const value = domain.trim().toLowerCase();
    add.mutate(
      { domain: value, org_id: orgId },
      {
        onSuccess: () => {
          toast(`Added ${value}. It is off.`);
          onClose();
        },
        onError: (failed) => {
          setError(failure(failed));
          document.getElementById("signup-domain")?.focus();
        },
      },
    );
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      title="Add domain"
      returnFocus={() => document.getElementById(ADD_DOMAIN_ID)}
      footer={
        <>
          <ErrorLine message={error} />
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="signup-domain-form" disabled={add.isPending}>
            Add domain
          </Button>
        </>
      }
    >
      <form id="signup-domain-form" onSubmit={submit} className="flex flex-col gap-5">
        <Field
          id="signup-domain"
          label="Email domain"
          help="The part after the @, for example nesta.org.uk. The domain starts off: turn it on from the list when you are ready."
        >
          {(describedBy) => (
            <input
              id="signup-domain"
              required
              autoComplete="off"
              spellCheck={false}
              aria-invalid={error !== null || undefined}
              aria-describedby={error !== null ? `${describedBy} signup-refusal` : describedBy}
              value={domain}
              onChange={(event) => setDomain(event.target.value)}
              className={INPUT_CLASS}
            />
          )}
        </Field>
        <Field id="signup-org" label="Organisation" error={orgMissing && orgId === "" ? CHOOSE_ORGANISATION : null}>
          {(describedBy) => (
            <OrganisationSelect
              id="signup-org"
              label="Organisation"
              organisations={organisations.data ?? []}
              value={orgId}
              onChange={setOrgId}
              describedBy={describedBy}
              invalid={orgMissing && orgId === ""}
            />
          )}
        </Field>
      </form>
    </Dialog>
  );
}
