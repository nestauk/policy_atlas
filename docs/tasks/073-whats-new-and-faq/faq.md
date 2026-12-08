# Frequently asked questions

> A copy of the text of the page at `/faq` (`frontend/src/views/info/FaqView.tsx`). The page is
> the source: when you change one, change the other. The diagrams of the page are tables here.

## About Policy Atlas

### What is Policy Atlas?

[Policy Atlas](https://www.nesta.org.uk/project/policy-atlas/) is an experimental, open-source,
AI-powered tool developed by Nesta that puts evidence at the centre of policymaking. It helps
policymakers ground decisions in the best available global evidence.

The user describes a policy problem. Policy Atlas searches millions of academic and policy
documents, screens and appraises what it finds, and returns a structured, fully cited output.
Evidence sifting that used to take weeks can now take minutes.

### What is Nesta, and why is Nesta building this?

[Nesta](https://www.nesta.org.uk/) is a research and innovation foundation. We design, test and
scale solutions to some of society's biggest challenges.

[Rapid policymaking](https://www.instituteforgovernment.org.uk/publication/rapid-policy-making) is
becoming increasingly common, yet the decisions being made have lasting consequences. The evidence
needed to inform these decisions is scattered across journals, think-tank reports, evaluations and
government publications. A rapid review can take up to a week, and a systematic review can take
months, which policy timelines rarely allow for.

Nesta's [Blueprint toolkit](https://blueprint.nesta.org.uk/) compared more than 30 obesity
policies on impact, evidence quality and cost. This work took two years to complete. Policy Atlas
began with a question: could any policy team produce a comparable output, for any policy area, in
a fraction of the time? Read more on the
[Policy Atlas project page](https://www.nesta.org.uk/project/policy-atlas/).

### Who can use Policy Atlas?

Policy Atlas is in private beta, which means that a limited group of users test it while we build
it. It is made for policymakers and the analysts who work with them.

To ask for access, fill in the "Request access" form on the [home page](/).

### What can it do today?

Policy Atlas supports three types of analysis. We call them capabilities.

- **Evidence search** finds and reads the evidence on a policy question and writes a report.
- **Options scoping** builds a list of policy options for a problem and compares the best of them
  with current policy.
- **Theory of change** draws the chain from an intervention to an outcome, and checks each link
  against evidence.

We're planning to build out further capabilities, such as stakeholder mapping, cost-benefit
analyses and reviewing existing policy proposals. The [What's new](/whats-new) page lists the
major updates and what is coming soon to the tool.

## Data, reliability and feedback

### Can I rely on the outputs?

Policy Atlas reports are intended to be used as a foundational step, and should be checked. AI can
make mistakes: it can misread a source or miss an important one. A search covers only the two
databases – OpenAlex and Overton – used by Policy Atlas.

### Which AI models does it use, and what happens to my data?

Policy Atlas uses the GPT-6 family of large language models from OpenAI (Luna, Terra and Sol) and
an embedding model from Cohere. It reaches them through Amazon Bedrock, a service of Amazon Web
Services. Bedrock does not share your questions or files with the companies that make the models,
and they are not used to train models.

Nonetheless, do not enter personal data or classified government information. The
[privacy notice](/privacy) and the [terms of use](/terms) have further details.

### How have we tested the tool?

Since February 2026, we have piloted with over 100 policymakers across five UK government
departments, including the Department for Energy Security and Net Zero (DESNZ), the Department of
Health and Social Care (DHSC) and the Department for Culture, Media and Sport (DCMS). The tool has
supported more than 1,000 evidence searches overall.

Through our pilots, Policy Atlas has been used in live work (eg, for a parliamentary inquiry and
senior briefings), with self-reported savings of 1–10 hours per task, and no factual errors
reported in any of the outputs in our most recent pilot. The most significant value adds from the
tool so far have been reported as:

- **Capacity:** Policy Atlas enables analysts to complete evidence work that otherwise would not
  be done.
- **Safety:** All pilot participants considered it to be much safer than general-purpose tools.
- **Authority:** It gives analysts increased confidence in claims and allows them to validate
  work.

Our initial internal evaluations show that Policy Atlas performs twice as well on search recall as
other prominent AI research tools.

We are developing more robust evaluation benchmarks and convening a collaborative on open
evaluation standards to develop shared benchmark tests for AI tools used in policymaking.

### How do I give feedback or report a problem?

Email [policyatlas@nesta.org.uk](mailto:policyatlas@nesta.org.uk) or use the in-app feedback
features.

## How it works

### How does an evidence search work?

An evidence search mirrors the steps of a systematic review. It is inspired by established
frameworks, such as [PICO](https://training.cochrane.org/handbook/current/chapter-03) to define
the question, [PRISMA 2020](https://doi.org/10.1136/bmj.n71) to record what was found, screened
and included, and the
[Maryland Scientific Methods Scale](https://whatworksgrowth.org/resources/the-scientific-maryland-scale/)
to grade the evidence.

Diagram: the six steps of an evidence search.

| Step | What happens | Model |
|---|---|---|
| 01 Plan | You type a question. The Agent turns it into a defined research question and screening criteria, which you can change. | GPT-6.1 Terra |
| 02 Search | Policy Atlas writes several search queries and sends them to the two databases. | GPT-6 Luna |
| 03 Screen | It reads the title and abstract of each result and keeps the ones that meet the criteria. | GPT-6 Luna |
| 04 Appraise | It records the type of each document and grades its evidence strength. | GPT-6 Luna |
| 05 Read | It collects the full text of each source where the text is accessible, and indexes it. | Cohere Embed v4 |
| 06 Write and check | It writes the report section by section. An independent model checks each claim against its source. | GPT-6.1 Terra writes, GPT-6 Luna checks |

Each task has a Sources tab that lists the documents behind the report, and a History tab that
records what was done.

### Where does the evidence come from?

Policy Atlas searches two academic and policy document databases:

- [OpenAlex](https://openalex.org/), an open index of more than 400 million research papers from
  all fields.
- [Overton](https://www.overton.io/), an index of more than 20 million policy documents from
  governments, think tanks and international organisations.

An evidence search does not search the open web. If the full text of a source is accessible,
Policy Atlas reads all of it. If not, it reads only the abstract, and the source is labelled
"Abstract only" in the Sources tab.

### How do I know that an AI-generated claim is supported?

Every AI-generated claim in a report links to a supporting quote in the original source. You can
select the citation to see the source and the quote.

Diagram: how each AI-generated claim is checked.

| Step | What happens | Model |
|---|---|---|
| 01 Claim | The writer makes a claim and links it to a supporting quote in the original source. | GPT-6.1 Terra |
| 02 Check | An independent model reads the claim and the quote, and decides if the quote supports the claim as worded. | GPT-6 Luna |
| 03 Result | A supported claim stays. A claim that fails the check is flagged. The check lowers the risk of hallucination
significantly, but it does not remove it: we recommend that you read the cited source before you
rely on a claim.

### What do the claim tiers mean?

Each claim in an evidence report is assigned a tier.

Diagram: the claim tiers, from the most direct support to none.

| Tier | Meaning |
|---|---|
| Tier 1: Direct quote | An exact quotation from the source directly backs up the claim. |
| Tier 2: Grounded | The claim is an inference that can be directly linked back to one of the sources. |
| Tier 3: Supported | The claim is a synthesis of evidence across several sources. |
| Tier 4: Reasoning | The claim is based on reasoning from the sources, but is not directly supported by any one source. |
| Unsupported | The sources do not support the claim in its current wording. |

### How does Policy Atlas judge the quality of the evidence?

Policy Atlas records the evidence category of each document and places it on an evidence
hierarchy. Study designs that give greater confidence about cause and effect rank higher, similar
to the
[Maryland Scientific Methods Scale](https://whatworksgrowth.org/resources/the-scientific-maryland-scale/).

Diagram: the evidence hierarchy, five categories of evidence strength and the document types in
each (a pyramid on the page, the strongest category first).

| Category | Document types |
|---|---|
| Very strong | Systematic reviews and meta-analyses |
| Strong | Randomised controlled trials and quasi-experimental studies |
| Moderate | Observational research studies |
| Limited | Modelling and simulation; policy syntheses and guidance; qualitative and contextual evidence |
| Weak | Expert opinion and commentary |

The evidence category comes from assessing the title and abstract; it is not a full assessment of
the study design. In the unlikely case that a document type falls outside the hierarchy, it is
categorised as "Unrated".

The evidence strength category influences the outputs in two ways. It is one of the signals, along
with recency and access to the full text, that decide which documents the report draws on most.
The AI model also sees the evidence category of each document, so each output can indicate how
strong the evidence behind a finding is.

This is an initial categorisation. Different policy questions need different kinds of evidence,
and we are considering how to make the hierarchy more flexible to accommodate different
preferences in future iterations of the tool.

#### Assessing evidence support for causal statements

Capabilities, such as theory of change and options scoping, assess evidence support for causal
statements. As part of this, Policy Atlas also considers whether the evidence is relevant to
users' chosen population and location. The tool weights each document by its quality and its
relevance, with a simplified form of the Balance Evidence Assessment Method (BEAM), from
[Christie et al. (2023)](https://doi.org/10.1111/csp2.13024).

- **Support:** An AI model decides if the document strongly supports, weakly supports or refutes
  the causal statement, or if the support is mixed.
- **Relevance:** How well the finding carries to your population and place (scale of 0-3).
- **Quality:** Using categories from the evidence hierarchy above (mapped to 0-3).
- **Weight:** Quality × Relevance ÷ 9.

Diagram: the evidence balance for an example statement. It has four columns: Refutes, Mixed,
Weakly supports and Strongly supports. Each block is one document, and a taller block has more
weight. Here the verdict is "Supported".

| Refutes | Mixed | Weakly supports | Strongly supports |
|---|---|---|---|
| 1 document (weight 0.33) | 1 document (0.44) | 3 documents (0.67, 0.33, 0.22) | 3 documents (1.00, 0.67, 0.44) |

The verdict for the statement, from "Supported" to "Evidence against", comes from the total weight
and the weighted average support. With little weight, it is "Not enough evidence".

### How does options scoping work?

Options scoping supports the early stage of an options appraisal, as the
[Green Book](https://www.gov.uk/government/publications/the-green-book-appraisal-and-evaluation-in-central-government)
describes it: a wide set of options, narrowed to a shortlist and compared with what happens if
current policy continues.

Diagram: the six steps of options scoping.

| Step | What happens | Model |
|---|---|---|
| 01 Plan | You describe the policy problem, the outcome you want and the place. The Agent drafts a plan with you. | GPT-6.1 Terra |
| 02 Baseline | It describes what happens if current policy continues: the "do nothing" option that the others are compared with. | GPT-6.1 Terra researches, GPT-6.1 Sol writes |
| 03 Longlist | It searches the evidence and groups the interventions it finds into a longlist of distinct options. | GPT-6 Luna extracts, GPT-6.1 Sol groups |
| 04 Shortlist | It proposes a shortlist that covers the range of choices. You decide which options stay. | GPT-6.1 Sol |
| 05 Assess | For each option on the shortlist, it runs a deeper search: where it was tried, what happened and what it would take. | GPT-6 Luna screens, GPT-6.1 Terra assesses |
| 06 Report | It writes one report that compares the assessed options with the baseline. | GPT-6.1 Sol |

### How does the theory of change capability work?

A theory of change sets out how an intervention leads to an outcome, step by step. Policy Atlas
follows the layout of the
[Magenta Book](https://www.gov.uk/government/publications/the-magenta-book): inputs, outputs,
outcomes and impact, with the assumptions behind each link.

Diagram: the six steps of a theory of change.

| Step | What happens | Model |
|---|---|---|
| 01 Plan | You describe the change you want, an intervention, or both. You can also upload a theory of change that you have. | GPT-6.1 Terra |
| 02 Draft | It drafts pathways from inputs to impact, with the ways the intervention could fail. | GPT-6.1 Sol |
| 03 Search | It runs one evidence search for each link in the chain, and screens the results. | GPT-6 Luna |
| 04 Discover | It adds mechanisms and failure modes that the evidence shows and the draft did not have, and merges duplicates. | GPT-6.1 Terra and GPT-6.1 Sol |
| 05 Judge | It reads each document against each link: does it support or refute the link, and how relevant is it to your setting? | GPT-6.1 Terra |
| 06 Summarise | It gives each link one evidence verdict, and turns the weak links into evaluation questions. | GPT-6.1 Terra and GPT-6.1 Sol |

The result is an interactive, editable theory of change diagram. Each link shows its evidence
verdict and the documents for and against it.
