import type { CSSProperties, ReactNode } from "react";
import { Link } from "react-router";

import { evidenceBalance, SUPPORT_LABEL } from "../../ui/brand/EvidenceBalance";
import { PROSE_LINK_CLASS } from "../../ui/brand/inlineActions";
import { useScrollWhenNavigated, type SidebarEntry } from "../ArtefactOutline";
import { ExternalNoticeLink, LegalList, LegalPage } from "../legal/LegalPage";

/** The id of a heading: the target of its entry in the contents list. */
function anchor(title: string): string {
  return title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}

/** One group of questions under a shared heading. */
function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-6">
      <h2 id={anchor(title)} className="border-b border-line-2 pb-2 font-sans text-heading font-semibold text-navy">
        {title}
      </h2>
      {children}
    </section>
  );
}

/** One question and its answer. */
function Question({ title, children }: { title: string; children: ReactNode }) {
  const id = anchor(title);
  useScrollWhenNavigated(id);
  return (
    <section className="space-y-3">
      <h3 id={id} className="font-sans text-lead font-semibold text-navy">{title}</h3>
      <div className="space-y-3 text-body text-ink">{children}</div>
    </section>
  );
}

type Step = {
  name: string;
  text: string;
  /** The AI model that does the step, as the reader knows its name. */
  model: string;
};

/**
 * A diagram of steps in order: numbered boxes with the cut corner of the
 * brand, read left to right and top to bottom, each with the AI model that
 * does the step in small print at its foot. It is a list, so a screen reader
 * reads the steps in order.
 *
 * Args:
 *   caption: One sentence that says what the diagram shows.
 *   steps: The steps in order.
 */
function StepDiagram({ caption, steps }: { caption: string; steps: Step[] }) {
  return (
    <figure className="my-2">
      <ol className="grid gap-3 sm:grid-cols-3">
        {steps.map((step, index) => (
          <li
            key={step.name}
            // Not focusable; the inset ring class keeps the cut-corner focus rule whole.
            className="cutout flex flex-col border-t-2 border-navy bg-paper px-4 py-3 focus-visible:-outline-offset-4"
          >
            <p className="font-display text-meta font-extrabold text-blue">
              {String(index + 1).padStart(2, "0")}
            </p>
            <p className="font-semibold text-navy">{step.name}</p>
            <p className="mt-1 mb-3 text-meta text-ink">{step.text}</p>
            <p className="mt-auto border-t border-line pt-2 text-caption text-grey">
              Model: {step.model}
            </p>
          </li>
        ))}
      </ol>
      <figcaption className="mt-2 text-meta text-grey">{caption}</figcaption>
    </figure>
  );
}

// The model names below are the ones the production model route gives each
// step (`backend/src/policy_atlas/model_routes.toml`, route `bedrock`). When
// a step moves to another model there, change its name here.
const LUNA = "GPT-6 Luna";
const TERRA = "GPT-6.1 Terra";
const SOL = "GPT-6.1 Sol";

const SEARCH_STEPS: Step[] = [
  {
    name: "Plan",
    text: "You type a question. The Agent turns it into a defined research question and screening criteria, which you can change.",
    model: TERRA,
  },
  {
    name: "Search",
    text: "Policy Atlas writes several search queries and sends them to the two databases.",
    model: LUNA,
  },
  {
    name: "Screen",
    text: "It reads the title and abstract of each result and keeps the ones that meet the criteria.",
    model: LUNA,
  },
  {
    name: "Appraise",
    text: "It records the type of each document and grades its evidence strength.",
    model: LUNA,
  },
  {
    name: "Read",
    text: "It collects the full text of each source where the text is accessible, and indexes it.",
    model: "Cohere Embed v4",
  },
  {
    name: "Write and check",
    text: "It writes the report section by section. An independent model checks each claim against its source.",
    model: `${TERRA} writes, ${LUNA} checks`,
  },
];

const CHECK_STEPS: Step[] = [
  {
    name: "Claim",
    text: "The writer makes a claim and links it to a supporting quote in the original source.",
    model: TERRA,
  },
  {
    name: "Check",
    text: "An independent model reads the claim and the quote, and decides if the quote supports the claim as worded.",
    model: LUNA,
  },
  {
    name: "Result",
    text: "A supported claim stays. A claim that fails is rewritten. If it still fails, it is labelled “Unsupported”.",
    model: TERRA,
  },
];

const SCOPING_STEPS: Step[] = [
  {
    name: "Plan",
    text: "You describe the policy problem, the outcome you want and the place. The Agent drafts a plan with you.",
    model: TERRA,
  },
  {
    name: "Baseline",
    text: "It describes what happens if current policy continues: the “do nothing” option that the others are compared with.",
    model: `${TERRA} researches, ${SOL} writes`,
  },
  {
    name: "Longlist",
    text: "It searches the evidence and groups the interventions it finds into a longlist of distinct options.",
    model: `${LUNA} extracts, ${SOL} groups`,
  },
  {
    name: "Shortlist",
    text: "It proposes a shortlist that covers the range of choices. You decide which options stay.",
    model: SOL,
  },
  {
    name: "Assess",
    text: "For each option on the shortlist, it runs a deeper search: where it was tried, what happened and what it would take.",
    model: `${LUNA} screens, ${TERRA} assesses`,
  },
  {
    name: "Report",
    text: "It writes one report that compares the assessed options with the baseline.",
    model: SOL,
  },
];

const TOC_STEPS: Step[] = [
  {
    name: "Plan",
    text: "You describe the change you want, an intervention, or both. You can also upload a theory of change that you have.",
    model: TERRA,
  },
  {
    name: "Draft",
    text: "It drafts pathways from inputs to impact, with the ways the intervention could fail.",
    model: SOL,
  },
  {
    name: "Search",
    text: "It runs one evidence search for each link in the chain, and screens the results.",
    model: LUNA,
  },
  {
    name: "Discover",
    text: "It adds mechanisms and failure modes that the evidence shows and the draft did not have, and merges duplicates.",
    model: `${TERRA} and ${SOL}`,
  },
  {
    name: "Judge",
    text: "It reads each document against each link: does it support or refute the link, and how relevant is it to your setting?",
    model: TERRA,
  },
  {
    name: "Summarise",
    text: "It gives each link one evidence verdict, and turns the weak links into evaluation questions.",
    model: `${TERRA} and ${SOL}`,
  },
];

/** The evidence hierarchy, strongest first: the band and its document types
 *  (`DEFAULT_RUBRIC` and `SCORE_LABELS` in the backend's `appraise` module). */
const HIERARCHY: { band: string; types: string; width: string }[] = [
  {
    band: "Very strong",
    types: "Systematic reviews and meta-analyses",
    width: "60%",
  },
  {
    band: "Strong",
    types: "Randomised controlled trials and quasi-experimental studies",
    width: "70%",
  },
  {
    band: "Moderate",
    types: "Observational research studies",
    width: "80%",
  },
  {
    band: "Limited",
    types: "Modelling and simulation; policy syntheses and guidance; qualitative and contextual evidence",
    width: "90%",
  },
  {
    band: "Weak",
    types: "Expert opinion and commentary",
    width: "100%",
  },
];

/** The evidence hierarchy as a pyramid: one row for each band, the strongest
 *  and narrowest first. On a small screen every row takes the full width. */
function HierarchyDiagram() {
  return (
    <figure className="my-2">
      <ol className="space-y-1">
        {HIERARCHY.map((row) => (
          <li
            key={row.band}
            style={{ "--w": row.width } as CSSProperties}
            className="mx-auto w-full border border-navy px-4 py-2 text-center text-navy sm:w-(--w)"
          >
            <p className="font-semibold">{row.band}</p>
            <p className="text-meta text-ink">{row.types}</p>
          </li>
        ))}
      </ol>
      <figcaption className="mt-2 text-meta text-grey">
        The evidence hierarchy: five categories of evidence strength and the document types in each.
      </figcaption>
    </figure>
  );
}

/** An example statement's documents on the balance: the weight of each is its
 *  quality × relevance ÷ 9. Their verdict by the rule is "Supported". */
const EXAMPLE_DOCUMENTS = [
  { support: "strong", weight: 9 / 9 },
  { support: "strong", weight: 6 / 9 },
  { support: "strong", weight: 4 / 9 },
  { support: "weak", weight: 6 / 9 },
  { support: "weak", weight: 3 / 9 },
  { support: "weak", weight: 2 / 9 },
  { support: "mixed", weight: 4 / 9 },
  { support: "refutes", weight: 3 / 9 },
];

/** A picture of the evidence balance that a theory of change shows for each
 *  link, and options scoping for each causal statement: four columns, each document a block as tall as its weight. */
function BalanceDiagram() {
  const columns = evidenceBalance(EXAMPLE_DOCUMENTS);
  return (
    <figure className="my-2">
      <div className="grid grid-cols-4 items-end gap-2" aria-hidden="true">
        {columns.map((column) => (
          <div
            key={column.support}
            className="flex min-h-16 flex-col-reverse gap-[3px] border-b-2 border-line-2 pb-[3px]"
          >
            {column.docs.map((doc, index) => (
              <div
                key={index}
                className="border border-navy"
                style={{ height: Math.round(doc.weight * 40) }}
              />
            ))}
          </div>
        ))}
      </div>
      <div className="mt-1 grid grid-cols-4 gap-2 text-center text-meta text-ink" aria-hidden="true">
        {columns.map((column) => (
          <span key={column.support}>{SUPPORT_LABEL[column.support]}</span>
        ))}
      </div>
      <figcaption className="mt-3 text-meta text-grey">
        The evidence balance for an example statement. Each block is one document, and a taller block
        has more weight. Here the verdict is “Supported”.
      </figcaption>
    </figure>
  );
}

/** What each claim tier means, in the order a report shows them (the labels
 *  are those of `TIER_LABEL` in the evidence module). */
const TIERS: { mark: string; name: string; meaning: string }[] = [
  { mark: "Tier 1", name: "Direct quote", meaning: "An exact quotation from the source directly backs up the claim." },
  { mark: "Tier 2", name: "Grounded", meaning: "The claim is an inference that can be directly linked back to one of the sources." },
  { mark: "Tier 3", name: "Supported", meaning: "The claim is a synthesis of evidence across several sources." },
  { mark: "Tier 4", name: "Reasoning", meaning: "The claim is based on reasoning from the sources, but is not directly supported by any one source." },
  { mark: "×", name: "Unsupported", meaning: "The sources do not support the claim in its current wording." },
];

/** The claim tiers as a ladder: one outlined row for each tier, the most
 *  direct support first, with the tier's number in a box at its left. The
 *  last row, a claim that failed its check, has a dashed outline. */
function TierDiagram() {
  return (
    <figure className="my-2">
      <ol className="space-y-1">
        {TIERS.map((tier, index) => (
          <li
            key={tier.name}
            className={`flex items-stretch border border-navy ${index === TIERS.length - 1 ? "border-dashed" : ""}`}
          >
            <p
              aria-hidden={tier.mark === "×"}
              className={`flex w-20 shrink-0 items-center justify-center border-r border-navy font-semibold text-navy ${index === TIERS.length - 1 ? "border-dashed" : ""}`}
            >
              {tier.mark}
            </p>
            <div className="px-4 py-2">
              <p className="font-semibold text-navy">{tier.name}</p>
              <p className="text-meta text-ink">{tier.meaning}</p>
            </div>
          </li>
        ))}
      </ol>
      <figcaption className="mt-2 text-meta text-grey">
        The claim tiers, from the most direct support to none.
      </figcaption>
    </figure>
  );
}

/** The contents list: each group, then its questions, in page order. The
 *  titles must match the `Group` and `Question` titles below. A question has
 *  a short label for the list, as a report section has. */
const part = (title: string): SidebarEntry => ({ kind: "part", id: anchor(title), title });
const question = (title: string, label: string): SidebarEntry => ({ id: anchor(title), title: label });
const CONTENTS: SidebarEntry[] = [
  part("About Policy Atlas"),
  question("What is Policy Atlas?", "What it is"),
  question("What is Nesta, and why is Nesta building this?", "Who builds it and why"),
  question("Who can use Policy Atlas?", "Who can use it"),
  question("What can it do today?", "What it can do"),
  part("Data, reliability and feedback"),
  question("Can I rely on the outputs?", "Reliability"),
  question("Which AI models does it use, and what happens to my data?", "AI models and your data"),
  question("How have we tested the tool?", "Testing"),
  question("How do I give feedback or report a problem?", "Feedback"),
  part("How it works"),
  question("How does an evidence search work?", "Evidence search"),
  question("Where does the evidence come from?", "Evidence sources"),
  question("How do I know that an AI-generated claim is supported?", "Claim checks"),
  question("What do the claim tiers mean?", "Claim tiers"),
  question("How does Policy Atlas judge the quality of the evidence?", "Evidence quality"),
  question("How does options scoping work?", "Options scoping"),
  question("How does the theory of change capability work?", "Theory of change"),
];

/**
 * Frequently asked questions at `/faq`: who makes Policy Atlas, what it does,
 * what happens to a person's data, how it was tested and how each capability
 * works. Answers use plain words and only as much technical detail as a
 * policy reader needs.
 */
export function FaqView() {
  return (
    <LegalPage title="Frequently asked questions" contents={CONTENTS}>
      <Group title="About Policy Atlas">
        <Question title="What is Policy Atlas?">
          <p>
            <ExternalNoticeLink href="https://www.nesta.org.uk/project/policy-atlas/">
              Policy Atlas
            </ExternalNoticeLink>{" "}
            is an experimental, open-source, AI-powered tool developed by Nesta that puts evidence
            at the centre of policymaking. It helps policymakers ground decisions in the best
            available global evidence.
          </p>
          <p>
            The user describes a policy problem. Policy Atlas searches millions of academic and
            policy documents, screens and appraises what it finds, and returns a structured, fully
            cited output. Evidence sifting that used to take weeks can now take minutes.
          </p>
        </Question>

        <Question title="What is Nesta, and why is Nesta building this?">
          <p>
            <ExternalNoticeLink href="https://www.nesta.org.uk/">Nesta</ExternalNoticeLink> is a
            research and innovation foundation. We design, test and scale solutions to some of
            society&apos;s biggest challenges.
          </p>
          <p>
            <ExternalNoticeLink href="https://www.instituteforgovernment.org.uk/publication/rapid-policy-making">
              Rapid policymaking
            </ExternalNoticeLink>{" "}
            is becoming increasingly common, yet the decisions being made have lasting
            consequences. The evidence needed to inform these decisions is scattered across
            journals, think-tank reports, evaluations and government publications. A rapid review
            can take up to a week, and a systematic review can take months, which policy timelines
            rarely allow for.
          </p>
          <p>
            Nesta&apos;s{" "}
            <ExternalNoticeLink href="https://blueprint.nesta.org.uk/">
              Blueprint toolkit
            </ExternalNoticeLink>{" "}
            compared more than 30 obesity policies on impact, evidence quality and cost. This work
            took two years to complete. Policy Atlas began with a question: could any policy team
            produce a comparable output, for any policy area, in a fraction of the time? Read more
            on the{" "}
            <ExternalNoticeLink href="https://www.nesta.org.uk/project/policy-atlas/">
              Policy Atlas project page
            </ExternalNoticeLink>
            .
          </p>
        </Question>

        <Question title="Who can use Policy Atlas?">
          <p>
            Policy Atlas is in private beta, which means that a limited group of users test it
            while we build it. It is made for policymakers and the analysts who work with them.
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
          <p>Policy Atlas supports three types of analysis. We call them capabilities.</p>
          <LegalList>
            <li>
              <strong>Evidence search</strong> finds and reads the evidence on a policy question
              and writes a report.
            </li>
            <li>
              <strong>Options scoping</strong> builds a list of policy options for a problem and
              compares the best of them with current policy.
            </li>
            <li>
              <strong>Theory of change</strong> draws the chain from an intervention to an outcome,
              and checks each link against evidence.
            </li>
          </LegalList>
          <p>
            We&apos;re planning to build out further capabilities, such as stakeholder mapping,
            cost-benefit analyses and reviewing existing policy proposals. The{" "}
            <Link to="/whats-new" className={PROSE_LINK_CLASS}>
              What&apos;s new
            </Link>{" "}
            page lists the major updates and what is coming soon to the tool.
          </p>
        </Question>
      </Group>

      <Group title="Data, reliability and feedback">
        <Question title="Can I rely on the outputs?">
          <p>
            Policy Atlas reports are intended to be used as a foundational step, and should be
            checked. AI can make mistakes: it can misread a source or miss an important one. A
            search covers only the two databases – OpenAlex and Overton – used by Policy Atlas.
          </p>
        </Question>

        <Question title="Which AI models does it use, and what happens to my data?">
          <p>
            Policy Atlas uses the GPT-6 family of large language models from OpenAI (Luna, Terra
            and Sol) and an embedding model from Cohere. It reaches them through Amazon Bedrock, a
            service of Amazon Web Services. Bedrock does not share your questions or files with
            the companies that make the models, and they are not used to train models.
          </p>
          <p>
            Nonetheless, do not enter personal data or classified government information. The{" "}
            <Link to="/privacy" className={PROSE_LINK_CLASS}>
              privacy notice
            </Link>{" "}
            and the{" "}
            <Link to="/terms" className={PROSE_LINK_CLASS}>
              terms of use
            </Link>{" "}
            have further details.
          </p>
        </Question>

        <Question title="How have we tested the tool?">
          <p>
            Since February 2026, we have piloted with over 100 policymakers across five UK
            government departments, including the Department for Energy Security and Net Zero
            (DESNZ), the Department of Health and Social Care (DHSC) and the Department for
            Culture, Media and Sport (DCMS). The tool has supported more than 1,000 evidence
            searches overall.
          </p>
          <p>
            Through our pilots, Policy Atlas has been used in live work (eg, for a parliamentary
            inquiry and senior briefings), with self-reported savings of 1–10 hours per task, and
            no factual errors reported in any of the outputs in our most recent pilot. The most
            significant value adds from the tool so far have been reported as:
          </p>
          <LegalList>
            <li>
              <strong>Capacity:</strong> Policy Atlas enables analysts to complete evidence work
              that otherwise would not be done.
            </li>
            <li>
              <strong>Safety:</strong> All pilot participants considered it to be much safer than
              general-purpose tools.
            </li>
            <li>
              <strong>Authority:</strong> It gives analysts increased confidence in claims and
              allows them to validate work.
            </li>
          </LegalList>
          <p>
            Our initial internal evaluations show that Policy Atlas performs twice as well on
            search recall as other prominent AI research tools.
          </p>
          <p>
            We are developing more robust evaluation benchmarks and convening a collaborative on
            open evaluation standards to develop shared benchmark tests for AI tools used in
            policymaking.
          </p>
        </Question>

        <Question title="How do I give feedback or report a problem?">
          <p>
            Email{" "}
            <a href="mailto:policyatlas@nesta.org.uk" className={PROSE_LINK_CLASS}>
              policyatlas@nesta.org.uk
            </a>{" "}
            or use the in-app feedback features.
          </p>
        </Question>
      </Group>

      <Group title="How it works">
        <Question title="How does an evidence search work?">
          <p>
            An evidence search mirrors the steps of a systematic review. It is inspired by
            established frameworks, such as{" "}
            <ExternalNoticeLink href="https://training.cochrane.org/handbook/current/chapter-03">
              PICO
            </ExternalNoticeLink>{" "}
            to define the question,{" "}
            <ExternalNoticeLink href="https://doi.org/10.1136/bmj.n71">
              PRISMA 2020
            </ExternalNoticeLink>{" "}
            to record what was found, screened and included, and the{" "}
            <ExternalNoticeLink href="https://whatworksgrowth.org/resources/the-scientific-maryland-scale/">
              Maryland Scientific Methods Scale
            </ExternalNoticeLink>{" "}
            to grade the evidence.
          </p>
          <StepDiagram caption="The six steps of an evidence search." steps={SEARCH_STEPS} />
          <p>
            Each task has a Sources tab that lists the documents behind the report, and a History
            tab that records what was done.
          </p>
        </Question>

        <Question title="Where does the evidence come from?">
          <p>Policy Atlas searches two academic and policy document databases:</p>
          <LegalList>
            <li>
              <ExternalNoticeLink href="https://openalex.org/">OpenAlex</ExternalNoticeLink>, an
              open index of more than 400 million research papers from all fields.
            </li>
            <li>
              <ExternalNoticeLink href="https://www.overton.io/">Overton</ExternalNoticeLink>, an
              index of more than 20 million policy documents from governments, think tanks and
              international organisations.
            </li>
          </LegalList>
          <p>
            An evidence search does not search the open web. If the full text of a source is
            accessible, Policy Atlas reads all of it. If not, it reads only the abstract, and the
            source is labelled “Abstract only” in the Sources tab.
          </p>
        </Question>

        <Question title="How do I know that an AI-generated claim is supported?">
          <p>
            Every AI-generated claim in a report links to a supporting quote in the original
            source. You can select the citation to see the source and the quote.
          </p>
          <StepDiagram caption="How each AI-generated claim is checked." steps={CHECK_STEPS} />
          <p>
            A claim that fails the check is flagged. The check lowers the risk of hallucination
            significantly, but it does not remove it: we recommend that you read the cited source
            before you rely on a claim.
          </p>
        </Question>

        <Question title="What do the claim tiers mean?">
          <p>Each claim in an evidence report is assigned a tier.</p>
          <TierDiagram />
        </Question>

        <Question title="How does Policy Atlas judge the quality of the evidence?">
          <p>
            Policy Atlas records the evidence category of each document and places it on an
            evidence hierarchy. Study designs that give greater confidence about cause and effect
            rank higher, similar to the{" "}
            <ExternalNoticeLink href="https://whatworksgrowth.org/resources/the-scientific-maryland-scale/">
              Maryland Scientific Methods Scale
            </ExternalNoticeLink>
            .
          </p>
          <HierarchyDiagram />
          <p>
            The evidence category comes from assessing the title and abstract; it is not a full
            assessment of the study design. In the unlikely case that a document type falls
            outside the hierarchy, it is categorised as “Unrated”.
          </p>
          <p>
            The evidence strength category influences the outputs in two ways. It is one of the
            signals, along with recency and access to the full text, that decide which documents
            the report draws on most. The AI model also sees the evidence category of each
            document, so each output can indicate how strong the evidence behind a finding is.
          </p>
          <p>
            This is an initial categorisation. Different policy questions need different kinds of
            evidence, and we are considering how to make the hierarchy more flexible to
            accommodate different preferences in future iterations of the tool.
          </p>

          <h4 className="pt-2 font-semibold text-navy">
            Assessing evidence support for causal statements
          </h4>
          <p>
            Capabilities, such as theory of change and options scoping, assess evidence support
            for causal statements. As part of this, Policy Atlas also considers whether the
            evidence is relevant to users’ chosen population and location. The tool weights each
            document by its quality and its relevance, with a simplified form of the Balance
            Evidence Assessment Method (BEAM), from{" "}
            <ExternalNoticeLink href="https://doi.org/10.1111/csp2.13024">
              Christie et al. (2023)
            </ExternalNoticeLink>
            .
          </p>
          <LegalList>
            <li>
              <strong>Support:</strong> An AI model decides if the document strongly supports,
              weakly supports or refutes the causal statement, or if the support is mixed.
            </li>
            <li>
              <strong>Relevance:</strong> How well the finding carries to your population and
              place (scale of 0-3).
            </li>
            <li>
              <strong>Quality:</strong> Using categories from the evidence hierarchy above (mapped
              to 0-3).
            </li>
            <li>
              <strong>Weight:</strong> Quality × Relevance ÷ 9.
            </li>
          </LegalList>
          <BalanceDiagram />
          <p>
            The verdict for the statement, from “Supported” to “Evidence against”, comes from the
            total weight and the weighted average support. With little weight, it is “Not enough
            evidence”.
          </p>
        </Question>

        <Question title="How does options scoping work?">
          <p>
            Options scoping supports the early stage of an options appraisal, as the{" "}
            <ExternalNoticeLink href="https://www.gov.uk/government/publications/the-green-book-appraisal-and-evaluation-in-central-government">
              Green Book
            </ExternalNoticeLink>{" "}
            describes it: a wide set of options, narrowed to a shortlist and compared with what
            happens if current policy continues.
          </p>
          <StepDiagram caption="The six steps of options scoping." steps={SCOPING_STEPS} />
        </Question>

        <Question title="How does the theory of change capability work?">
          <p>
            A theory of change sets out how an intervention leads to an outcome, step by step.
            Policy Atlas follows the layout of the{" "}
            <ExternalNoticeLink href="https://www.gov.uk/government/publications/the-magenta-book">
              Magenta Book
            </ExternalNoticeLink>
            : inputs, outputs, outcomes and impact, with the assumptions behind each link.
          </p>
          <StepDiagram caption="The six steps of a theory of change." steps={TOC_STEPS} />
          <p>
            The result is an interactive, editable theory of change diagram. Each link shows its
            evidence verdict and the documents for and against it.
          </p>
        </Question>
      </Group>
    </LegalPage>
  );
}
