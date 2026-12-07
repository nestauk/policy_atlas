import type { ReactNode } from "react";
import { Link } from "react-router";

import { PROSE_LINK_CLASS } from "../../ui/brand/inlineActions";
import { ExternalNoticeLink, LegalList, LegalPage } from "../legal/LegalPage";

/** One group of questions under a shared heading. */
function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-6">
      <h2 className="border-b border-line-2 pb-2 font-sans text-heading font-semibold text-navy">
        {title}
      </h2>
      {children}
    </section>
  );
}

/** One question and its answer. */
function Question({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <h3 className="font-sans text-lead font-semibold text-navy">{title}</h3>
      <div className="space-y-3 text-body text-ink">{children}</div>
    </section>
  );
}

/**
 * A diagram of steps in order: numbered boxes with the cut corner of the
 * brand, read left to right and top to bottom. It is a list, so a screen
 * reader reads the steps in order.
 *
 * Args:
 *   caption: One sentence that says what the diagram shows.
 *   steps: The steps in order, each with a short name and one sentence.
 */
function StepDiagram({
  caption,
  steps,
}: {
  caption: string;
  steps: { name: string; text: string }[];
}) {
  return (
    <figure className="my-2">
      <ol className="grid gap-3 sm:grid-cols-3">
        {steps.map((step, index) => (
          <li key={step.name} className="cutout border-t-2 border-navy bg-paper px-4 py-3">
            <p className="font-display text-meta font-extrabold text-blue">
              {String(index + 1).padStart(2, "0")}
            </p>
            <p className="font-semibold text-navy">{step.name}</p>
            <p className="mt-1 text-meta text-grey">{step.text}</p>
          </li>
        ))}
      </ol>
      <figcaption className="mt-2 text-meta text-grey">{caption}</figcaption>
    </figure>
  );
}

const SEARCH_STEPS = [
  {
    name: "Plan",
    text: "You describe your question. The Agent proposes a plan, and you can change it before the run starts.",
  },
  {
    name: "Search",
    text: "Policy Atlas writes several search queries and sends them to the two databases.",
  },
  {
    name: "Screen",
    text: "It reads the title and summary of each result and keeps the ones that are relevant to your question.",
  },
  {
    name: "Appraise",
    text: "It records what type of document each source is, and gives it an evidence strength.",
  },
  {
    name: "Read",
    text: "It collects the full text of each source where the text is free to read.",
  },
  {
    name: "Write and check",
    text: "It writes the report section by section, and checks each claim against the source that the claim cites.",
  },
];

const CHECK_STEPS = [
  {
    name: "Claim",
    text: "The writer makes a claim and names the passage in a source that supports it.",
  },
  {
    name: "Check",
    text: "A second AI step reads the claim and the passage, and decides if the passage supports the claim as worded.",
  },
  {
    name: "Result",
    text: "A supported claim stays. A claim that fails is rewritten. If it still fails, it is labelled “Unsupported”.",
  },
];

/**
 * Frequently asked questions at `/faq`: who makes Policy Atlas, what it does,
 * how an evidence search works and what happens to a person's data. Answers
 * use plain words and only as much technical detail as a policy reader needs.
 */
export function FaqView() {
  return (
    <LegalPage title="Frequently asked questions">
      <Group title="About Policy Atlas">
        <Question title="What is Policy Atlas?">
          <p>
            Policy Atlas is a tool that helps people who work on policy to find and use evidence.
            You ask a policy question in plain words. Policy Atlas searches research papers and
            policy documents, and writes a report in which each claim has a citation that you can
            check.
          </p>
          <p>
            It is a first version to work from, not a finished briefing. It supports your judgement
            and does not replace it.
          </p>
        </Question>

        <Question title="Who is Nesta, and why is Nesta building this?">
          <p>
            <ExternalNoticeLink href="https://www.nesta.org.uk/">Nesta</ExternalNoticeLink> is the
            UK&apos;s research and innovation foundation. It is a charity that designs, tests and
            scales solutions to some of society&apos;s biggest problems.
          </p>
          <p>
            Good policy starts from good evidence, but a careful review of the evidence can take
            weeks, and policy teams often have days. We are building Policy Atlas to find out if
            AI can make that work faster without making it less reliable. You can read more on the{" "}
            <ExternalNoticeLink href="https://www.nesta.org.uk/task/policy-atlas-harnessing-ai-to-improve-policy-design/">
              Policy Atlas project page
            </ExternalNoticeLink>
            .
          </p>
        </Question>

        <Question title="Who can use Policy Atlas?">
          <p>
            Policy Atlas is in private beta, which means that a limited group of people test it
            while we build it. It is made for analysts, policy officials and other people who work
            on policy.
          </p>
          <p>
            To ask for access, fill in the “Request access” form on the{" "}
            <Link to="/" className={PROSE_LINK_CLASS}>
              home page
            </Link>
            .
          </p>
        </Question>

        <Question title="What can it do today?">
          <p>Policy Atlas has three types of analysis. We call them capabilities.</p>
          <LegalList>
            <li>
              <strong>Evidence search</strong> finds and reads the evidence on a policy question
              and writes a report. Every user has it.
            </li>
            <li>
              <strong>Theory of change</strong> draws the chain from an intervention to an outcome,
              and checks each link against evidence. A small group is testing it.
            </li>
            <li>
              <strong>Options scoping</strong> builds a list of policy options for a problem and
              assesses the best of them. A small group is testing it.
            </li>
          </LegalList>
          <p>
            The{" "}
            <Link to="/whats-new" className={PROSE_LINK_CLASS}>
              What&apos;s new
            </Link>{" "}
            page lists the major updates and what is coming soon.
          </p>
        </Question>
      </Group>

      <Group title="How it works">
        <Question title="How does an evidence search work?">
          <p>
            An evidence search follows the steps of a rapid evidence review. You agree the plan,
            and then Policy Atlas does the work. You can read the report while it is written.
          </p>
          <StepDiagram
            caption="The six steps of an evidence search."
            steps={SEARCH_STEPS}
          />
          <p>
            Each task has a Sources tab that lists the documents behind the report, and a History
            tab that records what was done.
          </p>
        </Question>

        <Question title="Where does the evidence come from?">
          <p>Policy Atlas searches two databases:</p>
          <LegalList>
            <li>
              <ExternalNoticeLink href="https://openalex.org/">OpenAlex</ExternalNoticeLink>, an
              open index of research papers from all fields.
            </li>
            <li>
              <ExternalNoticeLink href="https://www.overton.io/">Overton</ExternalNoticeLink>, a
              database of policy documents from governments, think tanks and international
              organisations.
            </li>
          </LegalList>
          <p>
            It does not search the open web. If the full text of a source is free to read, Policy
            Atlas reads all of it. If not, it reads only the summary (the abstract), and the
            source is labelled “Abstract only”.
          </p>
        </Question>

        <Question title="How do I know that a claim is supported?">
          <p>
            Each claim in a report has a citation. Select the citation to see the source and the
            passage that the claim comes from. Before you see a claim, Policy Atlas checks it.
          </p>
          <StepDiagram caption="How each claim is checked." steps={CHECK_STEPS} />
          <p>
            A claim that fails the check is flagged and never hidden. The check lowers the number
            of errors, but it does not remove them: read the cited source before you rely on a
            claim.
          </p>
        </Question>

        <Question title="How does it judge the quality of the evidence?">
          <p>
            Each source gets an evidence strength in one of five bands, from Weak to Very strong.
            The band comes from the type of the document. For example, a review that combines
            many studies scores higher than one opinion piece. A document type that we do not
            score is shown as “Unrated”.
          </p>
          <p>
            This is a light rating from the title and summary of each source. It is not a full
            assessment of how well a study was done.
          </p>
        </Question>
      </Group>

      <Group title="Trust and your data">
        <Question title="Which AI models does it use, and what happens to my data?">
          <p>
            Policy Atlas uses large language models from OpenAI and Cohere. It reaches them through
            Amazon Bedrock, a service of Amazon Web Services. Bedrock does not share your questions
            or files with the companies that make the models, and they are not used to train
            models.
          </p>
          <p>
            Do not enter personal data or classified government information. The{" "}
            <Link to="/privacy" className={PROSE_LINK_CLASS}>
              privacy notice
            </Link>{" "}
            and the{" "}
            <Link to="/terms" className={PROSE_LINK_CLASS}>
              terms of use
            </Link>{" "}
            have the details.
          </p>
        </Question>

        <Question title="Can I rely on the outputs?">
          <p>
            Use them as a start, and check them. AI can make mistakes: it can misread a source or
            miss an important one. A search covers only the two databases, and only the documents
            that the search found. A report describes what the evidence says. It does not
            recommend a policy.
          </p>
        </Question>

        <Question title="How do I give feedback or report a problem?">
          <p>
            Email{" "}
            <a href="mailto:policyatlas@nesta.org.uk" className={PROSE_LINK_CLASS}>
              policyatlas@nesta.org.uk
            </a>
            . Feedback from users helps us to decide what we build next.
          </p>
        </Question>
      </Group>
    </LegalPage>
  );
}
