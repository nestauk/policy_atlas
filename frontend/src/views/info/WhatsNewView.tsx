import type { ReactNode } from "react";
import { Link } from "react-router";

import { Chip } from "../../ui/brand/Chip";
import { PROSE_LINK_CLASS } from "../../ui/brand/inlineActions";
import { LegalPage, LegalSection } from "../legal/LegalPage";

/** Where a reader sends feedback until the survey link exists. */
const FEEDBACK_HREF = "mailto:policyatlas@nesta.org.uk?subject=Policy%20Atlas%20feedback";

type Status = "Being tested" | "Planned";

/**
 * Work that has started but is not on for everyone. Keep three to five items
 * and no dates. When an item is on for everyone, move it into `MONTHS`.
 * "Being tested" means a testing group has it; "Planned" means work has started.
 */
const COMING_NEXT: { title: string; status: Status; body: string }[] = [
  {
    title: "Theory of change",
    status: "Being tested",
    body: "Draw the chain from a policy intervention to the outcome you want, and see how strong the evidence is for each link. Use it to test the logic of an idea or to plan an evaluation.",
  },
  {
    title: "Options scoping",
    status: "Being tested",
    body: "Ask what could be done about a policy problem. Policy Atlas builds a longlist of options from the evidence, helps you choose a shortlist, and assesses each option on the shortlist.",
  },
  {
    title: "Mapping stakeholders",
    status: "Planned",
    body: "Find the organisations and people who matter in a policy area, so you know who to speak to.",
  },
];

type Label = "New" | "Improved" | "Fixed";

type Item = {
  label: Label;
  /** The release date, the same date marked on the analytics charts. */
  date: string;
  /** Fixed lines have no title: the label says what they are. */
  title?: string;
  /** What changed, why it matters, what the reader can do now. */
  body: ReactNode;
  /** Large releases only: the place in the app where the capability lives. */
  link?: { to: string; text: string };
};

/**
 * The release record, newest month first, one month for each "What's new"
 * email. Large releases go first in their month. Small releases get no item;
 * fixes that users asked for share one "Fixed" item.
 */
const MONTHS: { month: string; items: Item[] }[] = [
  {
    month: "November 2026",
    items: [
      {
        label: "Improved",
        date: "24 November 2026",
        title: "Read the report while it is written",
        body: "The Result tab now shows each section of the report as Policy Atlas writes it, and the status bar says what the run is doing. You can start to read before the run is complete.",
      },
      {
        label: "New",
        date: "24 November 2026",
        title: "A second step when you sign in",
        body: "You now sign in with your password and a code from an authenticator app on your phone. This keeps your work safe if someone learns your password. The sign-in page tells you how to connect the app the first time.",
      },
      {
        label: "Improved",
        date: "24 November 2026",
        title: "Full texts are read faster",
        body: "Policy Atlas now collects and reads the full text of sources faster, so a run with many sources is complete sooner.",
      },
      {
        label: "Improved",
        date: "3 November 2026",
        title: "AI models now run inside Amazon Web Services",
        body: (
          <>
            Your questions and uploaded files now go to the AI models through Amazon Bedrock, a
            service of Amazon Web Services. Bedrock does not share them with the companies that
            make the models, and they are not used to train models. The{" "}
            <Link to="/privacy" className={PROSE_LINK_CLASS}>
              privacy notice
            </Link>{" "}
            has the details.
          </>
        ),
      },
    ],
  },
  {
    month: "October 2026",
    items: [
      {
        label: "Improved",
        date: "14 October 2026",
        title: "Search finds more of the relevant evidence",
        body: "An evidence search now runs more searches for each question, and it searches by meaning as well as by keyword. Reports draw on more of the relevant papers and policy documents.",
      },
      {
        label: "Improved",
        date: "12 October 2026",
        title: "Policy Atlas works on a phone",
        body: "The pages now fit a small screen. You can start a search, read a report and check its sources on your phone.",
      },
      {
        label: "Improved",
        date: "12 October 2026",
        title: "Authors and institutions for each source",
        body: "Each source now shows its authors and their institutions, so you can judge where a finding comes from before you open the document.",
      },
      {
        label: "Fixed",
        date: "12 October 2026",
        body: "The list of sources downloads as a spreadsheet file again. A source opens from “Most relevant sources”. The Sources tab shows the correct number of included sources. References in chat answers have the correct labels.",
      },
    ],
  },
  {
    month: "August 2026",
    items: [
      {
        label: "New",
        date: "13 August 2026",
        title: "Policy Atlas version 3, with Evidence search",
        body: "Ask a policy question in plain words. Policy Atlas plans a search with you, finds research papers and policy documents, and writes a report in which each claim has a citation that you can check.",
        link: { to: "/new?capability=evidence_search", text: "Start an evidence search" },
      },
    ],
  },
];

const LABEL_TONE = { New: "blue", Improved: "green", Fixed: "soft" } as const;

/**
 * "What's new" at `/whats-new`: the permanent record of releases for users,
 * with a short "Coming next" list above it. The monthly email points here.
 * The page is a record, not a promotion: edit the two lists above, and write
 * each item to say what changed, why it matters and what the reader can do.
 */
export function WhatsNewView() {
  return (
    <LegalPage title="What’s new">
      <p className="text-lead text-ink">
        This page lists the changes to Policy Atlas that you can see and use, newest first. Small
        fixes are not listed.
      </p>

      <LegalSection title="Coming next">
        <p>
          We have started work on these. We do not give dates, and the list can change. Tell us
          which of them you need most.
        </p>
        <ul className="space-y-5">
          {COMING_NEXT.map((item) => (
            <li key={item.title} className="border-l-2 border-line-2 pl-4">
              <h3 className="flex flex-wrap items-center gap-x-3 gap-y-1 font-semibold text-navy">
                {item.title}
                <Chip tone={item.status === "Being tested" ? "yellow" : "soft"}>{item.status}</Chip>
              </h3>
              <p className="mt-1">{item.body}</p>
            </li>
          ))}
        </ul>
      </LegalSection>

      {MONTHS.map(({ month, items }) => (
        <LegalSection key={month} title={month}>
          <ul className="space-y-6">
            {items.map((item, index) => (
              <li key={index}>
                <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-meta text-grey">
                  <Chip tone={LABEL_TONE[item.label]}>{item.label}</Chip>
                  {item.date}
                </p>
                {item.title !== undefined && (
                  <h3 className="mt-2 font-semibold text-navy">{item.title}</h3>
                )}
                <p className="mt-1">{item.body}</p>
                {item.link !== undefined && (
                  <p className="mt-2">
                    <Link to={item.link.to} className={PROSE_LINK_CLASS}>
                      {item.link.text}
                    </Link>
                  </p>
                )}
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
