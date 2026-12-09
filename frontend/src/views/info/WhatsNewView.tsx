import { Chip } from "../../ui/brand/Chip";
import { PROSE_LINK_CLASS } from "../../ui/brand/inlineActions";
import { Tooltip, TooltipProvider } from "../../ui/radix/Tooltip";
import { LegalPage, LegalSection } from "../legal/LegalPage";

/** Where a reader sends feedback until the survey link exists. */
const FEEDBACK_HREF = "mailto:policyatlas@nesta.org.uk?subject=Policy%20Atlas%20feedback";

/**
 * Work that has started but is not on for everyone, with no dates. When an
 * item is on for everyone, move it into `MONTHS`. `STATUS_MEANING` says what
 * each status means; the page shows it when the reader points at the status
 * or moves the keyboard focus to it.
 */
const STATUS_MEANING = {
  Testing: "We are testing a near-final version with users and making final changes.",
  Prototyping: "We are developing and testing an early version with a small group of users.",
  Planned: "We have decided to build this and will start soon.",
};

const COMING_SOON: { title: string; status: keyof typeof STATUS_MEANING; body: string }[] = [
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
 * email. Major updates only: each item has a short title, the version that
 * brought it, and one or two sentences on what changed.
 */
const MONTHS: { month: string; items: { title: string; version: string; body: string }[] }[] = [
  {
    month: "November 2026",
    items: [
      {
        title: "Amazon Bedrock for AI models",
        version: "v3.2.1",
        body: "We now use AI models through Amazon Bedrock, a service of Amazon Web Services, which will allow us to use the best models for Policy Atlas workflows. Bedrock inputs and outputs are not shared with model providers, and are not used to train base models.",
      },
      {
        title: "Faster responses",
        version: "v3.2.0",
        body: "The task agent responses and report writing feel much faster now.",
      },
      {
        title: "Two-factor authentication",
        version: "v3.1.4",
        body: "We increased the security of Policy Atlas by adding two-factor authentication (2FA), whereby users sign in with their password and a code from an authenticator app.",
      },
    ],
  },
  {
    month: "October 2026",
    items: [
      {
        title: "Search finds more of the relevant evidence",
        version: "v3.1.2",
        body: "We improved our evidence search performance through more effective use of paper citations, so that Policy Atlas finds more relevant and seminal publications.",
      },
    ],
  },
  {
    month: "August 2026",
    items: [
      {
        title: "Policy Atlas v3 and Evidence search",
        version: "v3.0.1",
        body: "New major version of Policy Atlas and evidence search capability: Policy Atlas plans an evidence search with you, finds, screens and appraises research papers and policy documents, and writes a report in which each claim has verified citations.",
      },
    ],
  },
];

/**
 * "What's new" at `/whats-new`: the record of major updates for users, with
 * a short "Features coming soon" list above it. The monthly email points here. To
 * change the page, edit the two lists above.
 */
export function WhatsNewView() {
  return (
    <LegalPage title="What’s new">
      <p className="text-lead text-ink">
        This page tracks major updates and improvements to Policy Atlas, as well as upcoming
        features.
      </p>

      <LegalSection title="Features coming soon">
        <TooltipProvider delayDuration={200}>
        <ul className="space-y-6">
          {COMING_SOON.map((item) => (
            <li key={item.title}>
              <h3 className="flex flex-wrap items-center gap-x-3 gap-y-1 font-semibold text-navy">
                {item.title}
                <Tooltip content={STATUS_MEANING[item.status]}>
                  {/* A button, so a keyboard reader can focus it and open the words too. */}
                  <button type="button" className="inline-flex cursor-help">
                    <Chip tone="soft">{item.status}</Chip>
                  </button>
                </Tooltip>
              </h3>
              <p className="mt-1">{item.body}</p>
            </li>
          ))}
        </ul>
        </TooltipProvider>
      </LegalSection>

      <LegalSection title="Major updates and improvements">
        {MONTHS.map(({ month, items }) => (
          <section key={month} className="space-y-3 pt-3">
            <h3 className="font-sans text-lead font-semibold text-navy">{month}</h3>
            <ul className="space-y-6">
              {items.map((item) => (
                <li key={item.title}>
                  <h4 className="flex flex-wrap items-baseline gap-x-3 font-semibold text-navy">
                    {item.title}
                    <span className="text-meta font-normal text-grey">{item.version}</span>
                  </h4>
                  <p className="mt-1">{item.body}</p>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </LegalSection>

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
