import type { ReactNode } from "react";
import { Link } from "react-router";

import { Chip } from "../../ui/brand/Chip";
import { PROSE_LINK_CLASS } from "../../ui/brand/inlineActions";
import { LegalPage, LegalSection } from "../legal/LegalPage";

/** Where a reader sends feedback until the survey link exists. */
const FEEDBACK_HREF = "mailto:policyatlas@nesta.org.uk?subject=Policy%20Atlas%20feedback";

/**
 * Work that has started but is not on for everyone, with no dates. When an
 * item is on for everyone, move it into `MONTHS`. "Testing" means a testing
 * group has it, "Prototyping" means we are trying out a first version, and
 * "Planned" means work has started.
 */
const COMING_SOON: { title: string; status: "Testing" | "Prototyping" | "Planned"; body: string }[] = [
  {
    title: "Theory of change",
    status: "Testing",
    body: "Draw the chain from a policy intervention to the outcome you want, and see how strong the evidence is for each link. Use it to test the logic of an idea or to plan an evaluation.",
  },
  {
    title: "Options scoping",
    status: "Testing",
    body: "Ask what could be done about a policy problem. Policy Atlas builds a longlist of options from the evidence, helps you choose a shortlist, and assesses each option on the shortlist.",
  },
  {
    title: "Mapping stakeholders",
    status: "Prototyping",
    body: "Find the organisations and people relevant to a policy area.",
  },
  {
    title: "Value for money",
    status: "Planned",
    body: "Produce evidence-based drafts of cost-benefit analyses.",
  },
];

/**
 * The release record, newest month first, one month for each "What's new"
 * email. Major updates only: each item has a short title and one or two
 * sentences on what changed.
 */
const MONTHS: { month: string; items: { title: string; body: ReactNode }[] }[] = [
  {
    month: "November 2026",
    items: [
      {
        title: "Reduced latency",
        body: "The task agent responses and report writing feel much faster now.",
      },
      {
        title: "Amazon Bedrock for AI models",
        body: (
          <>
            We now use AI models through Amazon Bedrock, a service of Amazon Web Services. See the{" "}
            <Link to="/privacy" className={PROSE_LINK_CLASS}>
              privacy notice
            </Link>{" "}
            for further details.
          </>
        ),
      },
      {
        title: "2FA (two-factor authentication)",
        body: "We increased the security of Policy Atlas by adding 2FA: you sign in with your password and a code from an authenticator app.",
      },
    ],
  },
  {
    month: "October 2026",
    items: [
      {
        title: "Search finds more of the relevant evidence",
        body: "We improved our evidence search performance by smarter use of citation graph data, so Policy Atlas finds more of the relevant publications.",
      },
    ],
  },
  {
    month: "August 2026",
    items: [
      {
        title: "Policy Atlas v3 and Evidence search",
        body: "New major version of Policy Atlas and evidence search capability: Policy Atlas plans an evidence search with you, finds, screens and appraises research papers and policy documents, and writes a report in which each claim has a verified citation.",
      },
    ],
  },
];

/**
 * "What's new" at `/whats-new`: the record of major updates for users, with
 * a short "Coming soon" list above it. The monthly email points here. To
 * change the page, edit the two lists above.
 */
export function WhatsNewView() {
  return (
    <LegalPage title="What’s new">
      <p className="text-lead text-ink">
        This page tracks major updates to Policy Atlas, along with features on the way.
      </p>

      <LegalSection title="Coming soon">
        <p>We have started work on these capabilities and features.</p>
        <ul className="space-y-6">
          {COMING_SOON.map((item) => (
            <li key={item.title}>
              <h3 className="flex flex-wrap items-center gap-x-3 gap-y-1 font-semibold text-navy">
                {item.title}
                <Chip tone="soft">{item.status}</Chip>
              </h3>
              <p className="mt-1">{item.body}</p>
            </li>
          ))}
        </ul>
      </LegalSection>

      {MONTHS.map(({ month, items }) => (
        <LegalSection key={month} title={month}>
          <ul className="space-y-6">
            {items.map((item) => (
              <li key={item.title}>
                <h3 className="font-semibold text-navy">{item.title}</h3>
                <p className="mt-1">{item.body}</p>
              </li>
            ))}
          </ul>
        </LegalSection>
      ))}

      <LegalSection title="Tell us what is missing">
        <p>
          Is there something that you need and cannot do yet?{" "}
          <a href={FEEDBACK_HREF} className={PROSE_LINK_CLASS}>
            Provide feedback here
          </a>
          .
        </p>
      </LegalSection>
    </LegalPage>
  );
}
