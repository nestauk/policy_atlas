/**
 * Real output of the assessment feasibility rounds (task B, home heating, and
 * the untried AI licensing option), reduced to what the mock needs: each
 * page's headline, ratings, written sections (sentences with their reference
 * numbers), tables and sources, the boiler ban's search plan, and the report's
 * sections. The mock's assessment and report fixtures are built from it.
 */
import type { MockParagraph } from "./fixtures";

type Source = { source_id: string; title: string; year: number | null; venue: string | null };
type Row = { cells: string[]; cite: number | null; cite_raw: string | null };
type Page = {
  headline: string;
  ratings: { label: string; words: string; why: string }[];
  sections: { key: string; heading: string; summary: string | null; items: MockParagraph[] }[];
  tables: Record<string, { columns: string[]; rows: Row[] }>;
  sources: Source[];
};

export const assessmentData: {
  boiler: Page;
  licensing: Page;
  boiler_lanes: { lane: string; searches: { source: string; query: string; why: string | null }[] }[];
  report: { sections: Record<string, MockParagraph[]>; sources: Source[] };
} = {
 "boiler": {
  "headline": "Banning new and replacement gas and oil boilers probably reduces home-heating emissions, but the additional UK saving depends on affordable, timely alternatives and remains unquantified.",
  "ratings": [
   {
    "label": "Potential impact",
    "words": "Moderate additional reduction by 2050",
    "why": "an early, comprehensive restriction could prevent substantial fossil lock-in"
   },
   {
    "label": "How sure",
    "words": "Moderate on direction; low on size",
    "why": "observed changes do not isolate the restriction’s additional effect"
   },
   {
    "label": "Tried",
    "words": "Four identified schemes; none robustly evaluated",
    "why": "implemented restrictions differ in coverage, exemptions and replacement requirements"
   },
   {
    "label": "In the United Kingdom now",
    "words": "Scotland new builds; no general replacement ban",
    "why": "existing rules do not prohibit covered replacements throughout the UK"
   },
   {
    "label": "Cost",
    "words": "Substantial household investment; national cost unknown",
    "why": "the restriction supplies neither installation funding nor delivery capacity"
   },
   {
    "label": "Main condition",
    "words": "Affordable low-carbon replacement when heating fails",
    "why": "a legal prohibition must translate into dependable heat in operation"
   }
  ],
  "sections": [
   {
    "key": "key_findings",
    "heading": "Key findings",
    "summary": null,
    "items": [
     {
      "bullets": [
       [
        {
         "text": "An installation ban probably cuts emissions by preventing another generation of gas and oil boilers, but working boilers remain until replacement; a moderate additional contribution by 2050 is plausible, not a quantified forecast."
        }
       ],
       [
        {
         "text": "The main UK extension would be to existing homes: Scotland already restricts direct-emissions heating in specified new buildings, while England’s legislated Future Homes and Buildings Standards are not yet applicable.",
         "cites": [
          1,
          2
         ]
        }
       ],
       [
        {
         "text": "Foreign restrictions show that replacement choices can change substantially, but there is no robust estimate of this ban’s additional UK emissions effect: Swiss officials reported around 90% renewable replacements in several cases without systematic verification.",
         "cites": [
          3,
          4
         ]
        }
       ],
       [
        {
         "text": "Affordability and breakdown response are central: government modelling put illustrative heat-pump installation costs at £9,300–£16,900 before subsidies, in 2024 prices, and the English off-grid consultation recognised that households often need replacements urgently.",
         "cites": [
          5,
          6
         ]
        }
       ],
       [
        {
         "text": "The decisive condition is not simply enforcing the prohibition, but providing a timely, affordable, properly commissioned alternative without shifting unacceptable costs or heating interruptions onto vulnerable households."
        }
       ]
      ]
     }
    ]
   },
   {
    "key": "option",
    "heading": "The option and where it stands in the United Kingdom",
    "summary": "From a specified date, government would prohibit installing gas and oil boilers in new homes and as replacements in existing homes; it would not require functioning boilers to be removed immediately.",
    "items": [
     [
      {
       "text": "From a specified date, government would prohibit installing gas and oil boilers in new homes and as replacements in existing homes; it would not require functioning boilers to be removed immediately."
      },
      {
       "text": "For assessing potential impact, the illustrative variant is a UK-wide start around 2030, limited exemptions and coverage of fossil-boiler components in hybrid heat pumps, which combine a heat pump with a boiler."
      },
      {
       "text": "That date is an assessment assumption, not an agreed proposal or a demonstrated delivery timetable."
      }
     ],
     [
      {
       "text": "The rule would need to distinguish replacement from repair, cover conversions and new connections where intended, and settle whether LPG and boilers using alternative fuels are included."
      },
      {
       "text": "A prohibition confined to gas and oil boilers would not automatically exclude coal, biomass or every other combustion appliance."
      },
      {
       "text": "A renewable-share requirement allowing some fossil heat, a technical or financial exemption, and a later prohibition on using remaining boilers are materially different variants.",
       "cites": [
        4,
        7,
        8
       ]
      }
     ],
     [
      {
       "text": "There is no general UK-wide new-and-replacement prohibition in the current baseline.",
       "cites": [
        2
       ]
      },
      {
       "text": "Scotland’s New Build Heat Standard applies to buildings seeking warrants from 1 April 2024 and some conversions, rather than ordinary replacements; its subsequent amendment permits bioenergy, peat and secondary heating systems.",
       "cites": [
        1,
        9
       ]
      },
      {
       "text": "England’s Future Homes and Buildings Standards are legislated, with guidance commencement dates of 24 March and 24 September 2027, but are not a general replacement restriction; Wales and Northern Ireland have no equivalent general prohibition established in the current baseline.",
       "cites": [
        2
       ]
      }
     ],
     [
      {
       "text": "The UK Government previously proposed phasing out new and replacement natural-gas boilers from 2035 and consulted on ending fossil-heating installations in England’s off-gas-grid homes from 2026, with a heat-pump-first approach and alternatives where that was impracticable.",
       "cites": [
        6,
        7
       ]
      },
      {
       "text": "Those proposals are not current law; Scotland also dropped its earlier proposed blanket 2045 prohibition on household fossil heating, which would have been a use backstop rather than this installation rule.",
       "cites": [
        2,
        10
       ]
      },
      {
       "text": "Existing grants and the UK Clean Heat Market Mechanism encourage alternatives, but the manufacturer mechanism still permits fossil-boiler sales and gives qualifying hybrids partial credit.",
       "cites": [
        11
       ]
      }
     ],
     [
      {
       "text": "Building regulation is devolved, and Scotland distinguishes its building powers from reserved regulation of gas, electricity and heating oil.",
       "cites": [
        12,
        13
       ]
      },
      {
       "text": "A common UK result would therefore require a legally workable combination of national rules or UK legislation, with advice on territorial powers and consent requirements."
      },
      {
       "text": "England’s off-grid consultation considered building regulations or new primary powers, with local-authority enforcement if building regulations were used.",
       "cites": [
        6
       ]
      }
     ]
    ]
   },
   {
    "key": "how",
    "heading": "How it is meant to work",
    "summary": "The ban acts directly on dependence on fossil heating: gas boilers accounted for 84% of primary heating systems in the cited 2021 UK comparison, while oil heated 63% of Northern Ireland homes in the April 2024 context—stock shares, not emissions shares.",
    "items": [
     [
      {
       "text": "The ban acts directly on dependence on fossil heating: gas boilers accounted for 84% of primary heating systems in the cited 2021 UK comparison, while oil heated 63% of Northern Ireland homes in the April 2024 context—stock shares, not emissions shares.",
       "cites": [
        14
       ]
      },
      {
       "text": "Removing the boiler option at construction or replacement should redirect investment into compliant heat pumps, heat networks or other systems, progressively reducing fossil-fuel use as the stock turns over."
      },
      {
       "text": "Net additional savings arise only where the rule changes what would otherwise have happened and the replacement operates with lower emissions; the ban itself does not correct heat loss, relative energy prices, financing constraints or installation quality."
      }
     ]
    ]
   },
   {
    "key": "impact",
    "heading": "Potential impact",
    "summary": "The ceiling is emissions from gas and oil heat that would otherwise continue, less emissions from replacement heat; a current UK-wide numerical ceiling is not established.",
    "items": [
     [
      {
       "text": "The ceiling is emissions from gas and oil heat that would otherwise continue, less emissions from replacement heat; a current UK-wide numerical ceiling is not established."
      },
      {
       "text": "Reach could be substantial: around 1.5 million gas boilers were sold in 2023, and fossil systems were described as typically designed for a 15-year life, allowing a 2030 restriction to affect much of the stock by 2050 without guaranteeing complete turnover.",
       "cites": [
        6,
        11
       ]
      },
      {
       "text": "For one English off-grid archetype, government modelled annual emissions of 0.5 tonnes for a heat pump against 4.4 tonnes for oil, assuming 15,000 kWh of heat demand and projected average electricity emissions over 20 years from 2026; this is not a national ban estimate.",
       "cites": [
        6
       ]
      },
      {
       "text": "We found no UK-wide estimate of this exact option’s incremental emissions savings through 2050; the reported saving of up to 30.4 MtCO₂ over 2033–37 concerned a different hybrid-system policy and is not an estimate or upper bound for this ban.",
       "cites": [
        6,
        7
       ]
      },
      {
       "text": "A moderate additional contribution to closing the 2050 home-heating emissions gap is plausible under the illustrative 2030 design, but the prize could be large if the no-ban baseline remains fossil-heavy, or small if existing policies deliver rapid switching anyway, implementation is late, or exemptions and continued repairs substantially reduce coverage."
      }
     ]
    ]
   },
   {
    "key": "tried",
    "heading": "Where it has been tried",
    "summary": "Four identified implemented schemes span four countries—Scotland in the UK, Norway, Denmark and Switzerland—but none has a robust outcome evaluation establishing the restriction’s additional effect.",
    "items": [
     [
      {
       "text": "Four identified implemented schemes span four countries—Scotland in the UK, Norway, Denmark and Switzerland—but none has a robust outcome evaluation establishing the restriction’s additional effect.",
       "cites": [
        1,
        3,
        4
       ]
      },
      {
       "text": "They are not four replications of the exact option: Scotland covers new buildings, Norway also bans oil use, and Danish and Swiss replacement restrictions have important limits.",
       "cites": [
        1,
        4
       ]
      }
     ],
     [
      {
       "text": "Switzerland provides the closest replacement-decision experience: Neuchâtel and Zurich required renewable replacement where technically and financially feasible, while other cantons used lower renewable-share requirements, generally accompanied by subsidies and advice.",
       "cites": [
        3
       ]
      },
      {
       "text": "Zurich’s rule, as described in a 2023 review, could not be enforced where the clean system’s lifetime cost exceeded fossil heating by more than 5%.",
       "cites": [
        4
       ]
      },
      {
       "text": "Officials interviewed in 2022 estimated fully renewable replacement shares around 90% in Jura and Lucerne and Neuchâtel single-family homes, but around 50% in Neuchâtel multi-family homes.",
       "cites": [
        3
       ]
      },
      {
       "text": "Those were unverified estimates from mainly proactive cantons, not measured compliance or causal impacts; nevertheless, they suggest that rules combined with practical support can change the normal replacement choice, while the lower multi-family share cautions against assuming uniform delivery.",
       "cites": [
        3
       ]
      }
     ],
     [
      {
       "text": "Norway illustrates a more complete oil phase-out, not the effect of an installation rule alone: its oil-heated dwelling share fell from 3% in 2017 to below 1% by the 2023 review, after a 2016 new-build restriction and a 2020 use ban.",
       "cites": [
        4
       ]
      },
      {
       "text": "Denmark’s reported heating-oil consumption halved following its restrictions, but the review gave no clear end date, and existing-building coverage excluded rural homes outside gas or district-heating areas.",
       "cites": [
        4
       ]
      },
      {
       "text": "Both experiences support the feasibility of moving away from oil, but neither isolates the restriction from other policies or supplies a UK gas-grid effect."
      }
     ],
     [
      {
       "text": "Scotland is the closest institutional case and the clearest delivery warning: the original new-build appraisal found no generally greater island barriers, but later island engagement identified constrained mini-grids, unreliable supply, ferry delays and repair difficulties.",
       "cites": [
        1,
        9
       ]
      },
      {
       "text": "Ministers subsequently allowed bioenergy, peat and secondary heating, so the initial breadth of the restriction did not survive unchanged.",
       "cites": [
        9
       ]
      },
      {
       "text": "This was a revision in response to practical constraints, not demonstrated failure to reduce emissions; it shows why national technical assumptions need testing against local resilience and maintenance."
      },
      {
       "text": "Additionality also varied before the rule: almost 75% of island new-build homes already used heat pumps in 2018–Q3 2022, whereas around 80% of new homes across Scotland used mains-gas boilers.",
       "cites": [
        1
       ]
      }
     ]
    ]
   },
   {
    "key": "evidence",
    "heading": "What the evidence shows",
    "summary": "Restrictions appear to redirect replacement choices, but the best observed shares come from officials’ estimates rather than verified before-and-after monitoring.",
    "items": [
     [
      {
       "text": "Restrictions appear to redirect replacement choices, but the best observed shares come from officials’ estimates rather than verified before-and-after monitoring.",
       "cites": [
        3
       ]
      },
      {
       "text": "The Swiss contrast between roughly 90% renewable replacement in several cases and 50% in some multi-family homes shows both the potential reach and the importance of property type.",
       "cites": [
        3
       ]
      },
      {
       "text": "Researchers also reported some owners installing fossil boilers just before restrictions began, sometimes encouraged by installers, but did not quantify that response.",
       "cites": [
        3
       ]
      }
     ],
     [
      {
       "text": "Timely installation of dependable alternatives is less well demonstrated at the scale a replacement ban would require."
      },
      {
       "text": "In Nesta’s small 2024–25 Scottish pilot, 9 of 18 engineers who installed a heat pump at home reported greatly increased confidence fitting one for customers, against 2 of 10 training-only respondents.",
       "cites": [
        15
       ]
      },
      {
       "text": "The self-selected groups did not establish a causal training effect or national workforce capacity, but the pilot indicated that practical experience can matter beyond classroom training.",
       "cites": [
        15
       ]
      }
     ],
     [
      {
       "text": "Lower fossil use can yield substantial emissions reductions, but operational performance and electricity generation remain decisive."
      },
      {
       "text": "Government modelling put heat-pump emissions at 0.074 kgCO₂e per kWh of heat in 2025, falling to 0.009 in 2035 under projected electricity decarbonisation.",
       "cites": [
        5
       ]
      },
      {
       "text": "By contrast, 28 Bristol social-housing installations with accessible data averaged a seasonal performance factor of 2.79—heat delivered per unit of electricity—illustrating a possible running-cost risk without establishing national performance.",
       "cites": [
        16
       ]
      }
     ],
     [
      {
       "text": "The largest evidential leap is from changed installations to additional net UK emissions savings over time."
      },
      {
       "text": "A Swiss model nearly eliminated fossil heating by 2050 under installation restrictions, with exemptions retaining more systems; a French model met its carbon-neutrality constraint in 99% of ban scenarios against 52% under its current-policy comparison.",
       "cites": [
        8,
        17
       ]
      },
      {
       "text": "The French percentages describe scenarios meeting a constraint, not emissions reductions, and its model assumed fixed boiler lives without life-extending repairs while inconsistently identifying the start as 2025 or 2030.",
       "cites": [
        17
       ]
      },
      {
       "text": "These results show how replacement restrictions can work under assumed behaviour, not what UK households, installers and networks will deliver."
      }
     ]
    ]
   },
   {
    "key": "views",
    "heading": "Where views differ",
    "summary": "The strongest case for the ban is avoiding long-lived fossil investment and giving suppliers and network operators confidence to prepare, an argument made in the Government’s English off-grid consultation.",
    "items": [
     [
      {
       "text": "The strongest case for the ban is avoiding long-lived fossil investment and giving suppliers and network operators confidence to prepare, an argument made in the Government’s English off-grid consultation.",
       "cites": [
        6
       ]
      },
      {
       "text": "The Heat Pump Association supported a 2026 phase-out and said the market could deliver, while seeking more support for lower-income households; Calor argued that an early off-grid restriction would disadvantage rural owners and favoured greater choice, including hybrids and renewable liquid fuels.",
       "cites": [
        18,
        19
       ]
      },
      {
       "text": "Both organisations have commercial interests, and neither position establishes the capacity or cost of delivery throughout the UK."
      }
     ],
     [
      {
       "text": "The central objection is compulsion at an expensive, potentially urgent household decision, before finance and dependable alternatives are assured."
      },
      {
       "text": "Low-income owners unable to borrow could face debt, delayed replacement or inadequate heat, while older and disabled residents may be particularly exposed to interruption."
      },
      {
       "text": "Tenants could bear rent increases without controlling the investment: a French model found that progressive subsidies benefited low-income owners but could leave low-income private tenants worse off where landlords passed costs into rents and subsidy eligibility followed landlords’ incomes.",
       "cites": [
        17
       ]
      },
      {
       "text": "That is a conditional model result, not an observed UK rent effect; protecting tenants requires considering rent and heating bills together."
      }
     ],
     [
      {
       "text": "There is a genuine trade-off between flexibility and emissions coverage: the Government warned that sustainable biomass is limited and combustion can damage air quality, while hydrogen-ready boilers burning gas are not low-carbon and hybrid savings depend on the heat pump’s actual contribution.",
       "cites": [
        6,
        7
       ]
      },
      {
       "text": "Exemptions can protect difficult properties but also become a route to routine fossil replacement if evidence requirements are weak."
      },
      {
       "text": "Listed buildings, flats and space constraints were practical concerns in Swiss implementation, rather than evidence that every such property is unsuitable.",
       "cites": [
        3
       ]
      }
     ],
     [
      {
       "text": "Support for the principle does not settle acceptance of its costs: Scottish new-build consultees broadly supported the approach but raised fuel-poverty, grid, skills and maintenance concerns, and were not a representative public sample.",
       "cites": [
        20
       ]
      },
      {
       "text": "A Swiss survey experiment found that distributional information reduced support and the redistribution tested did not restore it, although respondents preferred a boiler ban to the compared retrofit obligation; no effect sizes were reported in its abstract.",
       "cites": [
        21
       ]
      },
      {
       "text": "Citizens Advice and other consumer organisations called for inspection and remediation after insulation failures, while the Energy Saving Trust argued for accessible advice and adequate grants; these are arguments for safeguards, not evidence that boiler restrictions themselves cause defects.",
       "cites": [
        22,
        23
       ]
      }
     ]
    ]
   },
   {
    "key": "here",
    "heading": "Would it work in the United Kingdom",
    "summary": "The argument is strongest on targeting a large fossil-heated stock and changing the replacement decision; it is weakest on translating that change into an additional, affordable UK outcome at scale.",
    "items": [
     [
      {
       "text": "The argument is strongest on targeting a large fossil-heated stock and changing the replacement decision; it is weakest on translating that change into an additional, affordable UK outcome at scale."
      },
      {
       "text": "Technical suitability for many homes and falling electricity emissions support feasibility, but do not fill the holes in legal authority, property-level costs, household finance, bills and rents, emergency service capacity, workmanship, local networks, enforcement, exemptions or behavioural responses."
      },
      {
       "text": "Nor does technical feasibility establish how much switching would happen without the ban."
      }
     ],
     [
      {
       "text": "For the untried UK-wide replacement element, the smallest fair test would be a legally authorised, time-limited mandatory pilot, with matched areas assigned to earlier or later implementation and the same advice, finance and emergency-heat package in both groups."
      },
      {
       "text": "One matched pair per nation could test feasibility, but a pre-specified sample-size calculation would determine whether that was enough to estimate effects reliably."
      },
      {
       "text": "Following repairs and replacements for at least two heating seasons would need to show more low-carbon installations than the comparison areas, without unacceptable periods without adequate heat or household hardship, while measuring costs, performance, exemptions, advance purchases and non-compliance."
      },
      {
       "text": "That comparison would isolate the restriction’s added effect given support; the support package’s own cost and benefit would still need comparison with today’s baseline."
      }
     ]
    ]
   },
   {
    "key": "takes",
    "heading": "What it would take",
    "summary": "Owners and landlords would initially pay installation and financing costs, unless grants or other support shifted them to taxpayers; developers could pass costs to purchasers, although Scotland’s appraisal found the house-price effect difficult to predict.",
    "items": [
     [
      {
       "text": "Owners and landlords would initially pay installation and financing costs, unless grants or other support shifted them to taxpayers; developers could pass costs to purchasers, although Scotland’s appraisal found the house-price effect difficult to predict.",
       "cites": [
        6,
        13
       ]
      },
      {
       "text": "Government modelled an unsubsidised low-temperature air-source heat pump at £9,300 for a small on-gas terrace and £16,900 for a large off-gas detached home, in 2024 prices; these are illustrative installation costs, not national averages or the additional cost over replacement boilers.",
       "cites": [
        5
       ]
      },
      {
       "text": "Public costs would also include advice, administration, temporary heat, inspections and redress, but a national total is not reported."
      }
     ],
     [
      {
       "text": "Running costs would need separate attention from purchase support: July 2026 capped unit prices implied electricity cost about 3.56 times gas per kWh, not a current November tariff or a direct comparison of useful heat costs.",
       "cites": [
        25
       ]
      },
      {
       "text": "Government’s illustrative small-terrace comparison gave annual running costs of £600 for a heat pump against £1,300 for an electric combi, in 2024 prices averaged over 2025–42; it was not a gas-boiler comparison or an observed bill saving.",
       "cites": [
        5
       ]
      },
      {
       "text": "Existing support cannot simply be assumed to cover the compulsory transition: eligibility differs across nations, ECO4 and the Great British Insulation Scheme ended in March 2026, and announced loans or bill reductions are not the same as operational support.",
       "cites": [
        2
       ]
      }
     ],
     [
      {
       "text": "Set-up would require a lead-in for law, guidance, household planning and supply-chain expansion; England’s 2021 off-grid proposal allowed roughly five years to its proposed 2026 start, but that was not a proven delivery timetable.",
       "cites": [
        6
       ]
      },
      {
       "text": "A Scottish compliance study estimated 3–6 months for a linked-data portal or 12–18 months for a new central database, not for preparing the whole market.",
       "cites": [
        26
       ]
      },
      {
       "text": "Emissions effects would then accumulate over boiler replacement cycles rather than appearing fully at commencement."
      }
     ],
     [
      {
       "text": "Workforce preparation would have to cover design, practical installation, commissioning, maintenance and aftercare, not training places alone."
      },
      {
       "text": "In Northern Ireland’s 2026 consultation, 60 of 69 respondents to the capacity question considered installer numbers insufficient for higher short- to medium-term demand; this was a self-selected consultation, not a workforce census.",
       "cites": [
        24
       ]
      },
      {
       "text": "The Scottish home-installation pilot also encountered difficulty accessing intended supplementary Home Energy Scotland funding, showing that administrative access can impede even a small capacity-building programme.",
       "cites": [
        15
       ]
      }
     ],
     [
      {
       "text": "Powers and enforcement would need explicit duties for those commissioning and installing systems, reporting requirements, proportionate inspections, sanctions and an appeal route for exemptions."
      },
      {
       "text": "A temporary emergency-heating route could protect households during breakdown, but an unrestricted permission for emergency fossil replacements could become the normal route around the rule."
      },
      {
       "text": "Data-sharing would also need a legal and practical basis: Scottish compliance research found only 55% of homes had an assessed EPC and identified sharing and privacy issues in linking datasets.",
       "cites": [
        26
       ]
      }
     ],
     [
      {
       "text": "Dependencies include suitable electrical connections, distribution reinforcement, low-carbon generation and genuinely low-carbon network heat; government expected most electricity expansion costs to fall on electricity billpayers, with some property connection charges.",
       "cites": [
        5,
        6
       ]
      },
      {
       "text": "Building improvements may be necessary in particular homes, but England’s consultation did not propose forcing major wall insulation at replacement where that made a low-temperature heat pump impracticable.",
       "cites": [
        6
       ]
      }
     ],
     [
      {
       "text": "Coordination would span the UK Government, devolved administrations, local authorities, regulators, network operators, landlords and installers, including Northern Ireland’s separate regulatory arrangements."
      },
      {
       "text": "The hardest operational task is aligning those services around a household’s replacement date, particularly when failure comes without warning; advance assessment and temporary heat could buy time, but their cost and reliability under a compulsory system remain untested."
      }
     ]
    ]
   },
   {
    "key": "not_known",
    "heading": "What is not known",
    "summary": null,
    "items": [
     {
      "bullets": [
       [
        {
         "text": "How much additional UK emissions reduction would different start dates and coverage deliver through 2050, against a baseline that includes existing grants, manufacturer obligations and national new-build rules?"
        }
       ],
       [
        {
         "text": "What would households, taxpayers and energy billpayers pay in each nation, including property alterations, finance, network reinforcement, emergency heat and administration, and how would bills and rents change?"
        }
       ],
       [
        {
         "text": "Can installers and networks provide reliable, properly commissioned replacements quickly enough at breakdown, including in rural, island, rented and constrained properties?"
        }
       ],
       [
        {
         "text": "How would owners and installers respond through advance purchases, extended repairs, exemptions, non-compliance or switching to other fuels, and how much would each response erode savings?"
        }
       ],
       [
        {
         "text": "Which legal and enforcement arrangements would deliver consistent coverage across the four nations, with workable reporting, appeals and protection against household hardship?"
        }
       ]
      ]
     }
    ]
   }
  ],
  "tables": {
   "tried": {
    "columns": [
     "Place",
     "Period",
     "What was done",
     "State now",
     "Evaluated by"
    ],
    "rows": [
     {
      "cells": [
       "Scotland, UK",
       "April 2024; amended January 2025",
       "Restricted direct-emissions heating in specified new buildings and conversions; later combustion exceptions",
       "In force",
       "Official appraisal; no outcome evaluation"
      ],
      "cite": 1,
      "cite_raw": "D092 L12-19"
     },
     {
      "cells": [
       "Norway",
       "2016 new buildings; January 2020 oil use",
       "Restricted new oil heating, then prohibited using oil heat in buildings",
       "In force",
       "International review; no attributable impact evaluation"
      ],
      "cite": 9,
      "cite_raw": "D117 L11-20"
     },
     {
      "cells": [
       "Denmark",
       "2013 new buildings; 2016 existing buildings",
       "Fossil-heating restrictions; existing-building oil restriction limited to gas or district-heating areas",
       "In force",
       "International review; no attributable impact evaluation"
      ],
      "cite": 4,
      "cite_raw": "D098 L311-318"
     },
     {
      "cells": [
       "Zurich, Switzerland",
       "Start date not established",
       "Required clean replacement subject to technical feasibility and lifetime-cost conditions",
       "In force",
       "International review and cantonal interviews; no robust impact evaluation"
      ],
      "cite": 4,
      "cite_raw": "D098 L388-402"
     }
    ]
   },
   "here": {
    "columns": [
     "Condition",
     "In the United Kingdom",
     "Basis"
    ],
    "rows": [
     {
      "cells": [
       "Clear legal coverage and enforceable duties",
       "Absent for the general replacement ban; could be arranged",
       "National building rules exist, but the precise cross-UK powers and consent route need legal advice."
      ],
      "cite": 6,
      "cite_raw": "D066 L382-395"
     },
     {
      "cells": [
       "Technically feasible replacement",
       "In place for many properties; full coverage not known",
       "GB modelling estimated sufficient comfort at low flow temperatures in 87% of on-gas and 78% of off-gas fossil-heated homes; this did not establish affordable installation."
      ],
      "cite": 5,
      "cite_raw": "D024 L1157-1164"
     },
     {
      "cells": [
       "Affordable investment and suitable bills",
       "In place in part; adequacy not known",
       "Grants differ by nation and eligibility; electricity prices, finance and actual efficiency remain material."
      ],
      "cite": 2,
      "cite_raw": "UK policy baseline, 2026"
     },
     {
      "cells": [
       "Installer, commissioning and emergency capacity",
       "Not known at required scale; could be arranged",
       "Small pilots and consultation responses do not establish national capacity or rapid breakdown response."
      ],
      "cite": 15,
      "cite_raw": "D040 L826-858"
     },
     {
      "cells": [
       "Network access and dependable low-carbon energy",
       "In place in part; local readiness not known",
       "Electricity emissions are projected to fall, but island mini-grids exposed specific constraints."
      ],
      "cite": 24,
      "cite_raw": "D003 L1179-1203"
     },
     {
      "cells": [
       "Reporting, inspection, redress and exemption control",
       "Could be arranged; comprehensive monitoring absent",
       "Scottish research found no existing dataset with sufficient accuracy and coverage for related standards."
      ],
      "cite": 5,
      "cite_raw": "D024 L921-967"
     }
    ]
   },
   "takes": {
    "columns": [
     "Requirement",
     "Assessment"
    ],
    "rows": [
     {
      "cells": [
       "Cost",
       "National incremental cost not reported"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Time to set up",
       "Multi-year preparation; exact duration unknown"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Time to effect",
       "Gradual stock turnover after commencement"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Workforce",
       "Installation and aftercare capacity unproven"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Who decides",
       "UK and devolved governments; legal route unresolved"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Dependencies",
       "Finance, suitable systems, networks, low-carbon energy"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Coordination",
       "Four nations and local delivery partners"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Delivery complexity",
       "High, especially at emergency replacement"
      ],
      "cite": null,
      "cite_raw": null
     }
    ]
   }
  },
  "sources": [
   {
    "source_id": "c1000000-0000-4000-8000-000000000001",
    "title": "New Build Heat Standard 2024: island communities impact assessment",
    "year": 2023,
    "venue": "The Scottish Government"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000002",
    "title": "UK policy baseline, 2026",
    "year": null,
    "venue": null
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000003",
    "title": "Decarbonising existing buildings with heat pumps – Early evidence and policy analysis for Switzerland",
    "year": 2026,
    "venue": "PLOS Climate"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000004",
    "title": "International heat and energy efficiency policy review",
    "year": 2023,
    "venue": "ClimateXChange"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000005",
    "title": "Exploring the role of alternative clean heating solutions",
    "year": 2025,
    "venue": "The UK Government"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000006",
    "title": "Phasing out the installation of fossil fuel heating in homes off the gas grid",
    "year": 2021,
    "venue": "The UK Government"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000007",
    "title": "Improving boiler standards and efficiency",
    "year": 2022,
    "venue": "The UK Government"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000008",
    "title": "Distributional impacts of decarbonizing the Swiss residential sector on key societal actors",
    "year": 2026,
    "venue": "Research Square"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000009",
    "title": "New Build Heat Standard (amended) 2024: island communities impact assessment",
    "year": 2024,
    "venue": "The Scottish Government"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000010",
    "title": "Exploring Barriers to Residential Heat Pump Adoption: A UK Case Study of User Behaviour",
    "year": 2026,
    "venue": "Energies"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000011",
    "title": "The Clean Heat Market Mechanism Regulations 2025",
    "year": 2025,
    "venue": "Legislation.gov.uk"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000012",
    "title": "Reforming Consumer Protection for Home Upgrade Schemes",
    "year": 2026,
    "venue": "The UK Government"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000013",
    "title": "New Build Heat Standard 2024: fairer Scotland duty assessment",
    "year": 2023,
    "venue": "The Scottish Government"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000014",
    "title": "fossil_heat",
    "year": null,
    "venue": null
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000015",
    "title": "Start at Home",
    "year": 2025,
    "venue": "NESTA"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000016",
    "title": "Five things the UK government should do to boost confidence in heat pumps",
    "year": 2026,
    "venue": "NESTA"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000017",
    "title": "Banning new gas boilers as a no-regret mitigation option",
    "year": 2025,
    "venue": "Nature Communications"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000018",
    "title": "BUS0010 - Boiler Upgrade Scheme",
    "year": 2022,
    "venue": "UK Parliament Select Committee Publications"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000019",
    "title": "Calor Gas Limited (HEA0092)",
    "year": 2023,
    "venue": "UK Parliament Select Committee Publications"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000020",
    "title": "New Build Heat Standard: consultation - part two analysis",
    "year": 2023,
    "venue": "The Scottish Government"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000021",
    "title": "Redistribution is unlikely to overcome distributional concerns about regulatory climate policies in the residential sector",
    "year": 2026,
    "venue": "SocArXiv (OSF Preprints)"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000022",
    "title": "E3G, Citizens Advice, Centre for Sustainable Energy, Friends of the Earth, Greenpeace, and Ashden (FEE0023)",
    "year": 2025,
    "venue": "UK Parliament Select Committee Publications"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000023",
    "title": "BUS0020 - Boiler Upgrade Scheme",
    "year": 2022,
    "venue": "UK Parliament Select Committee Publications"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000024",
    "title": "Government Response to Support for Low Carbon Heat in the Residential Sector Consultation",
    "year": 2026,
    "venue": "Department for the Economy (Northern Ireland)"
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000025",
    "title": "relative_energy_prices",
    "year": null,
    "venue": null
   },
   {
    "source_id": "c1000000-0000-4000-8000-000000000026",
    "title": "Heat in buildings data for digital compliance",
    "year": 2024,
    "venue": "ClimateXChange"
   }
  ]
 },
 "licensing": {
  "headline": "An untried frontier-model licence may reduce serious UK AI harm by making safety conditions enforceable, but its case rests on model experiments and permission systems in other sectors rather than demonstrated harm reduction.",
  "ratings": [
   {
    "label": "Potential impact",
    "words": "Potentially substantial for particular severe risks",
    "why": "the share of overall UK harm within reach is unknown"
   },
   {
    "label": "How sure",
    "words": "Low confidence in net safety effect",
    "why": "no evaluated frontier-model licensing regime establishes additional harm reduction"
   },
   {
    "label": "Tried",
    "words": "Not established for frontier models",
    "why": "operating relatives regulate different activities or impose duties without prior permission"
   },
   {
    "label": "In the United Kingdom now",
    "words": "Voluntary testing, not a verified licensing regime",
    "why": "announced legislation does not establish commencement or licensing powers"
   },
   {
    "label": "Cost",
    "words": "Unknown; testing, supervision and delay matter",
    "why": "there is no defensible UK cost estimate for this option"
   },
   {
    "label": "Main condition",
    "words": "Evidence must lead to effective, additional controls",
    "why": "more access and a legal gate do not themselves prevent harm"
   }
  ],
  "sections": [
   {
    "key": "key_findings",
    "heading": "Key findings",
    "summary": null,
    "items": [
     {
      "bullets": [
       [
        {
         "text": "Licensing would give government a decision right that testing alone does not: covered development or deployment could not lawfully proceed without permission."
        },
        {
         "text": "The UK already has voluntary AISI testing, security hardening and incident capabilities; a comprehensive statutory frontier-model licensing regime is not established by the verified position.",
         "cites": [
          1,
          2,
          3,
          4
         ]
        }
       ],
       [
        {
         "text": "The strongest safety case is preventing a particular dangerous release or security failure that existing arrangements would miss; the share of total UK AI harm this could address cannot be judged."
        }
       ],
       [
        {
         "text": "Tests can uncover serious weaknesses without proving safety: in one US–UK agent exercise, tailored attacks raised measured success from 11% to 81% compared with baseline attacks.",
         "cites": [
          5
         ]
        },
        {
         "text": "These were experimental attack results, not real-world incident rates.",
         "cites": [
          5
         ]
        }
       ],
       [
        {
         "text": "We found no evaluation showing that frontier-model licensing reduced serious harm.",
         "cites": [
          6,
          7,
          8,
          9
         ]
        },
        {
         "text": "Its decisive comparison is with mandatory access, testing and security duties backed by a prohibition power—not with doing nothing."
        }
       ]
      ]
     }
    ]
   },
   {
    "key": "option",
    "heading": "The option and where it stands in the United Kingdom",
    "summary": "A licence is prior authorisation, not registration or a requirement to submit test results.",
    "items": [
     [
      {
       "text": "A licence is prior authorisation, not registration or a requirement to submit test results."
      },
      {
       "text": "The variant assessed here would cover both development and deployment above a revisable compute or capability threshold, with separate permissions where their risks differ."
      },
      {
       "text": "Developers would notify before covered activity, provide a safety case and secure evaluator access, and obtain a decision before proceeding; continuing conditions could govern model security, release, tool access, incidents and material changes."
      },
      {
       "text": "The authority could require remediation, restrict activity, refuse permission or suspend it, with reasons and an appeal route."
      }
     ],
     [
      {
       "text": "The UK’s operating foundation is AISI testing through voluntary developer relationships, international evaluation cooperation, NCSC guidance, government-system hardening, an autonomous-agent incident capability, and sectoral and data-protection controls.",
       "cites": [
        1,
        2,
        3
       ]
      },
      {
       "text": "The Government stated in 2025 that it intended legislation for developers of the most powerful models, but did not specify a licence.",
       "cites": [
        4
       ]
      },
      {
       "text": "A 2026 parliamentary committee judged voluntary cooperation insufficient and recommended statutory access and safety requirements, including a developer duty, rather than a specified licensing scheme.",
       "cites": [
        10
       ]
      },
      {
       "text": "The latest verified voluntary-access position is dated 22 October 2026; commencement of frontier legislation or stronger cyber-reporting duties by 26 November 2026 is not established.",
       "cites": [
        1,
        2,
        3
       ]
      }
     ],
     [
      {
       "text": "The clearest explicit licensing advocacy was US-facing: OpenAI’s Sam Altman called for an agency able to license activity above a capability scale, enforce standards and withdraw permission; Microsoft’s Brad Smith expressed a similar message.",
       "cites": [
        6
       ]
      },
      {
       "text": "These statements are not a settled industry position on a UK regime."
      },
      {
       "text": "UK primary legislation would need to establish the prohibited activities, authority, objectives and enforcement powers; delegated rules could update technical thresholds within statutory limits."
      },
      {
       "text": "Parliament would also need to decide whether licensing sits in a new regulator, an existing institution or a separated statutory function using AISI expertise, and assess devolved competence and legislative consent."
      },
      {
       "text": "Making AISI statutory would not by itself create licensing powers: its predecessor was explicitly described in 2023 as not a regulator.",
       "cites": [
        11
       ]
      }
     ]
    ]
   },
   {
    "key": "how",
    "heading": "How it is meant to work",
    "summary": "The chain is notification and compulsory access, followed by testing and an authorisation decision, followed by remediation or restrictions that reduce exposure to dangerous capabilities.",
    "items": [
     [
      {
       "text": "The chain is notification and compulsory access, followed by testing and an authorisation decision, followed by remediation or restrictions that reduce exposure to dangerous capabilities."
      },
      {
       "text": "It acts most directly on incomplete assurance and gaps in accountability, and only through those controls on cyber misuse, chemical-biological misuse and dangerous autonomous action."
      },
      {
       "text": "No share of UK harm is established for these drivers; the reported suggestion that frontier cyber capability doubled approximately every five months was a capability assessment, not a measured UK harm trend.",
       "cites": [
        1,
        2,
        3
       ]
      }
     ]
    ]
   },
   {
    "key": "impact",
    "heading": "Potential impact",
    "summary": "The ceiling is the serious UK harm that conditions on covered developers could change, not all harm involving AI.",
    "items": [
     [
      {
       "text": "The ceiling is the serious UK harm that conditions on covered developers could change, not all harm involving AI."
      },
      {
       "text": "A high threshold was proposed by the Centre for European Reform to capture only a handful of then-current models, but this was a design preference, not measured UK coverage.",
       "cites": [
        12
       ]
      },
      {
       "text": "Changing a widely used model could therefore reach many users indirectly, while leaving smaller models, overseas internal development and unsafe downstream integration outside effective control."
      },
      {
       "text": "We found no numerical UK estimate of licensing’s harm reduction; UK appraisal discussion identified both changes in catastrophic-risk probability and foregone innovation as difficult to quantify.",
       "cites": [
        13
       ]
      },
      {
       "text": "Its size against the overall safety gap cannot be judged: it could make a large difference to a particular severe pathway, be negligible if other measures produce the same changes, or have an adverse net effect if risk shifts elsewhere and beneficial tools are delayed."
      }
     ]
    ]
   },
   {
    "key": "tried",
    "heading": "Comparable policies",
    "summary": "We found no operating regime matching a capability- or compute-triggered licence for frontier-model development or deployment; explicit examples remain proposals.",
    "items": [
     [
      {
       "text": "We found no operating regime matching a capability- or compute-triggered licence for frontier-model development or deployment; explicit examples remain proposals.",
       "cites": [
        6,
        7,
        14,
        15
       ]
      },
      {
       "text": "Six related schemes are established as operating or having operated across three countries and the European Union: EU high-risk conformity assessment, its limited Northern Ireland application, California autonomous-vehicle permits, two successive Zambian bank-licensing regimes and US nuclear-reactor licensing.",
       "cites": [
        9,
        16,
        17,
        18,
        19
       ]
      },
      {
       "text": "Three have evaluations identified—the EU framework and the two Zambian banking regimes—but none evaluates the specified frontier-model licence.",
       "cites": [
        16,
        18,
        20
       ]
      },
      {
       "text": "The closest useful comparisons are California’s continuing permission system and the EU’s AI obligations: the former supplies decision architecture from autonomous vehicles, while the latter addresses AI directly without a general prior licence."
      }
     ],
     [
      {
       "text": "California: a continuing gate for autonomous vehicles. Manufacturers needed a permit before public-road testing and first had to test under controlled conditions approximating the intended operating domain.",
       "cites": [
        9
       ]
      },
      {
       "text": "Deployment required a separate application specifying operating conditions, safety evidence and cybersecurity certifications; specified changes required amended approval, and the department could suspend permission immediately on defined grounds, with a hearing route.",
       "cites": [
        9
       ]
      },
      {
       "text": "California reported 55 companies holding approved road-testing permits in 2018.",
       "cites": [
        21
       ]
      },
      {
       "text": "That demonstrates administrative use, not fewer crashes; the transferable feature from vehicle regulation is staged permission and continuing supervision, not a safety-effect estimate."
      },
      {
       "text": "General-purpose models also lack the vehicle’s bounded task, geography and physical enforcement setting."
      }
     ],
     [
      {
       "text": "European Union: AI duties rather than a general licence. The general-purpose-model provisions described in 2024 presumed systemic risk above 10²⁵ training floating-point operations, with notification, evaluation, mitigation, incident-reporting and cybersecurity duties, alongside routes to contest classification and Commission designation powers.",
       "cites": [
        8
       ]
      },
      {
       "text": "This is distinct from the Act’s high-risk-system conformity assessments and does not supply a recommended UK threshold."
      },
      {
       "text": "Practical classification proved less straightforward than a simple label suggests: two non-binding RISE pilots, covering manufacturing inspection and district-heating forecasting, exposed incomplete documentation and unclear provider–deployer responsibilities.",
       "cites": [
        22
       ]
      },
      {
       "text": "They did not measure safety gains or licensing costs, but they show why intended use and control arrangements matter even before authorisation.",
       "cites": [
        22
       ]
      },
      {
       "text": "No failed frontier-licensing case is established; these implementation difficulties are not evidence that an operating licence failed."
      }
     ]
    ]
   },
   {
    "key": "evidence",
    "heading": "What the evidence shows",
    "summary": "Finding covered activity and obtaining evidence: administrative mechanisms are demonstrated, but additional UK access is unmeasured.",
    "items": [
     [
      {
       "text": "Finding covered activity and obtaining evidence: administrative mechanisms are demonstrated, but additional UK access is unmeasured."
      },
      {
       "text": "California’s 55 permit holders show that a vehicle-permission system can organise applications; China’s different, service-focused AI registration system generated 1,843 public filing and registration entries between April 2024 and August 2026.",
       "cites": [
        21,
        23
       ]
      },
      {
       "text": "The former carries over application administration from vehicle regulation; China’s different institutions and content-control objectives limit its relevance, and neither count establishes complete coverage, substantive scrutiny or harm prevented."
      },
      {
       "text": "For the UK, the committee identified missing access powers, but did not quantify material evidence withheld or delayed.",
       "cites": [
        10
       ]
      }
     ],
     [
      {
       "text": "Testing capabilities: experiments reliably show that methods matter, not that a universal safety pass mark exists."
      },
      {
       "text": "In January 2024 Gemini 1.0 tests, Ultra solved 24 of 81 InterCode cyber challenges, but none of the tested models solved any of 13 harder Hack The Box challenges; the researchers judged those agents unlikely to be useful autonomous attackers on those tasks.",
       "cites": [
        24
       ]
      },
      {
       "text": "The tests used underlying models without product safety filters, were incomplete, and could not establish the capabilities of later or fine-tuned systems.",
       "cites": [
        24
       ]
      },
      {
       "text": "The 11%-to-81% agent attack comparison illustrates sensitivity to test design; more generally, results depend on prompts, tools, compute and operating conditions, so failure to elicit a capability does not establish its absence.",
       "cites": [
        5
       ]
      }
     ],
     [
      {
       "text": "Turning findings into sound decisions: mitigations can work experimentally, but decision errors remain unquantified."
      },
      {
       "text": "In a simulated code-sabotage game, a stronger defender reduced successful insertions from 26.6% to 7.8%, while false positives in controls rose from 6.3% to 27.3%.",
       "cites": [
        25
       ]
      },
      {
       "text": "A separate constructed experiment recovered 95.6% of original measured dangerous-capability performance from a deliberately underperforming model, but its authors warned that unforeseen concealment could escape the method.",
       "cites": [
        25
       ]
      },
      {
       "text": "These are experimental results, not licence-decision error rates: they expose the trade-off between missed danger and unnecessary restrictions without resolving it."
      }
     ],
     [
      {
       "text": "Maintaining controls: continuing supervision is procedurally feasible, but its additional safety effect is unknown."
      },
      {
       "text": "California’s autonomous-vehicle rules required amended applications for specified changes and provided suspension powers; what carries over is change control and urgent intervention, not evidence that these powers would control evolving AI agents.",
       "cites": [
        9
       ]
      },
      {
       "text": "An AI regime would need to recognise that new tools, permissions or deployment settings can alter risk without changing the original model weights."
      }
     ],
     [
      {
       "text": "Preventing serious UK harm is the decisive leap: there is no measured licensing effect linking evidence, decisions and controls to fewer incidents."
      },
      {
       "text": "A restriction only adds safety if it changes what would otherwise happen and blocks a harmful pathway rather than displacing it to another model or jurisdiction."
      },
      {
       "text": "Licensing would not itself patch victims’ systems, ensure safe hospital integration or prevent users over-relying on inaccurate outputs."
      },
      {
       "text": "More reported incidents after commencement could reflect better detection, while fewer could reflect resilience measures or international changes rather than the licence."
      }
     ]
    ]
   },
   {
    "key": "views",
    "heading": "Where views differ",
    "summary": "The threshold dispute concerns two different errors. CER favours high, clear thresholds covering only a few models to limit uncertainty and burden; former US communications regulator Tom Wheeler argues that frontier-only licensing leaves harmful smaller, modifiable models outside the gate and favours enforceable standards across providers.",
    "items": [
     [
      {
       "text": "The threshold dispute concerns two different errors. CER favours high, clear thresholds covering only a few models to limit uncertainty and burden; former US communications regulator Tom Wheeler argues that frontier-only licensing leaves harmful smaller, modifiable models outside the gate and favours enforceable standards across providers.",
       "cites": [
        6,
        12
       ]
      },
      {
       "text": "Compute offers early warning but is a proxy requiring revision as efficiency changes; capability is closer to the concern but requires tests before the authority necessarily knows who is covered.",
       "cites": [
        13,
        26
       ]
      },
      {
       "text": "An entity licence could scrutinise a large developer’s governance across models, but may miss a new entrant; model-specific permissions are more targeted but multiply update decisions."
      }
     ],
     [
      {
       "text": "The testing dispute is about knowledge versus independence. CER favours developer-led assessment under independent supervision because developers understand their systems and public expertise is scarce; the Future of Life Institute, commenting on a proposed US bill, argues that self-certification lets firms grade their own work and favours independent verification and prevention powers.",
       "cites": [
        12,
        27
       ]
      },
      {
       "text": "Neither position establishes the best UK arrangement: developer testing can be selective, while independent testing requires scarce expertise and sensitive access."
      },
      {
       "text": "RUSI proposes tiered access, least privilege and time limits to limit theft and weaponisation risks; these are proposed safeguards rather than a tested licensing protocol.",
       "cites": [
        28
       ]
      }
     ],
     [
      {
       "text": "The strongest institutional objection is that permission could become incumbent protection. Wheeler draws on US spectrum licensing, where the transferable warning concerns capture and privileged access, although scarce spectrum differs fundamentally from copyable AI models.",
       "cites": [
        6
       ]
      },
      {
       "text": "Fixed legal, testing and security costs could bear more heavily on smaller developers, while established firms gain influence over criteria and standards."
      },
      {
       "text": "Users could face higher prices or delayed beneficial tools, and interpret a licence as a government safety guarantee."
      },
      {
       "text": "Conversely, credible common standards could support adoption by making activity acceptable, an argument raised in a British Academy–Office for AI roundtable rather than demonstrated for this option.",
       "cites": [
        29
       ]
      }
     ],
     [
      {
       "text": "Open release creates a genuine control conflict. Stability AI’s Ben Brooks argued that California’s proposed SB 1047 could deter open models because developers cannot recall distributed files or control all modifications; its sponsor, Senator Scott Wiener, disputed that it would stifle open source.",
       "cites": [
        30
       ]
      },
      {
       "text": "Those were interested positions on a different proposal, not observed licensing outcomes.",
       "cites": [
        30
       ]
      },
      {
       "text": "Conditions limited to what developers can control before release preserve more openness but leave residual misuse risk; promises to control every later use may be impossible to fulfil."
      },
      {
       "text": "Demos adds that frontier legislation could distract from harms in critical deployments unless accompanied by a broader agenda.",
       "cites": [
        31
       ]
      }
     ]
    ]
   },
   {
    "key": "here",
    "heading": "Would it work in the United Kingdom",
    "summary": "The supported argument is that the UK has useful testing capacity and could create stronger leverage over covered, compliant developers.",
    "items": [
     [
      {
       "text": "The supported argument is that the UK has useful testing capacity and could create stronger leverage over covered, compliant developers."
      },
      {
       "text": "The unresolved links are threshold accuracy, additional access, secure evaluation, tolerable-risk criteria, decision accuracy, effective remediation, post-change supervision, overseas compliance, economic burden and the gate’s advantage over binding duties."
      },
      {
       "text": "Northern Ireland also needs specific legal treatment: 2025 ministerial correspondence described limited product-related EU AI Act application through the Windsor Framework, with wider application requiring a separate UK–EU process.",
       "cites": [
        17
       ]
      }
     ],
     [
      {
       "text": "The smallest fair first test would be a six-to-nine-month, non-binding shadow licensing exercise within existing AISI work, including several near-threshold models, an overseas provider and, where feasible, an open-model developer."
      },
      {
       "text": "Before each case, freeze what strengthened voluntary arrangements would already test or change; then compare two independent panels applying prior permission and mandatory duties with a prohibition power to the same evidence."
      },
      {
       "text": "It would need to show obtainable coverage evidence, verified additional findings, implemented remedies, and justified decisions that differ because of the gate—not merely more paperwork."
      },
      {
       "text": "It should record refusals to participate, panel disagreements, staff and developer costs, delays, access security and update handling, with urgent findings acted on immediately rather than withheld for comparison."
      },
      {
       "text": "A shadow exercise cannot establish compulsory compliance or rare-harm prevention; progression would require a narrowly scoped statutory live phase and independent review of actual notification, decisions and enforcement."
      }
     ]
    ]
   },
   {
    "key": "takes",
    "heading": "What it would take",
    "summary": "Cost. Government would fund secure infrastructure, specialist recruitment, casework, enforcement and appeals; developers would bear application, testing, security, remediation and delay costs, with possible pass-through to users.",
    "items": [
     [
      {
       "text": "Cost. Government would fund secure infrastructure, specialist recruitment, casework, enforcement and appeals; developers would bear application, testing, security, remediation and delay costs, with possible pass-through to users."
      },
      {
       "text": "The closest official cost appraisal concerned a different EU high-risk application regime: in 2021 the Commission modelled documentation and traceability at €4,390 per product for an efficient firm, with price year unspecified.",
       "cites": [
        20
       ]
      },
      {
       "text": "It adjusted for assumed existing activity, kept recurring human oversight separate and excluded some robustness costs; it is not a UK frontier-licensing estimate.",
       "cites": [
        20
       ]
      },
      {
       "text": "Fees could recover expenditure but would not remove resource costs, and fixed charges could disproportionately deter smaller applicants."
      }
     ],
     [
      {
       "text": "Time. An illustrative planning range is 18–36 months for legislation, recruitment, secure systems, guidance, dry runs and transition—not an evidenced delivery forecast."
      },
      {
       "text": "Behaviour could change during consultation, binding effects would begin when duties and decisions apply, and attributable harm reduction could take years to assess."
      },
      {
       "text": "Service standards would need separate clocks for application completeness, applicant corrections, substantive review and appeal, rather than automatic approval when a deadline expires."
      }
     ],
     [
      {
       "text": "Workforce. Evaluators would need support from cybersecurity and misuse specialists, infrastructure engineers, statisticians, investigators, case officers, economists and lawyers, with senior expertise able to challenge applicants."
      },
      {
       "text": "DSIT identified 524 UK AI-assurance suppliers in 2024, including 84 specialists, but that broad market was not a count of qualified frontier evaluators; no fully active AI-assurance certification schemes had then been issued by UK-accredited organisations.",
       "cites": [
        5
       ]
      }
     ],
     [
      {
       "text": "Powers. Legislation would need evidence and inspection powers, secure-access duties, proportionate sanctions, urgent suspension, reasoned decisions and prompt appeals."
      },
      {
       "text": "Published criteria should specify how inconclusive evidence leads to further testing, restricted activity or refusal; neither uncertainty nor an incomplete application should silently become approval."
      }
     ],
     [
      {
       "text": "Dependencies. A candidate design would use compute for early notification and a reviewable capability-based designation power, defining how fine-tuning, combined training runs and material changes count."
      },
      {
       "text": "Effective overseas provision rules would depend on discoverable activity, obtainable evidence, useful sanctions and international cooperation; legal territorial scope alone would not deliver these."
      },
      {
       "text": "Secure testing would require isolated environments, vetted personnel, logging and incident procedures, particularly where product safeguards are bypassed."
      }
     ],
     [
      {
       "text": "Coordination. DSIT, AISI and the decision-maker would need operating arrangements with NCSC, incident responders, the ICO, financial and health regulators, devolved administrations and overseas authorities."
      },
      {
       "text": "Cloud providers and developers would be important to notification and evidence gathering, while independent evaluators, smaller firms and open-model communities would need meaningful participation without controlling the standards."
      },
      {
       "text": "Alignment with EU evidence requirements could reduce duplication but would not replace a UK decision."
      }
     ],
     [
      {
       "text": "What proved hard. The RISE pilots exposed documentation and responsibility gaps, while EU implementation guidance reported delays in harmonised standards.",
       "cites": [
        22,
        32
       ]
      },
      {
       "text": "For licensing, the central operational difficulty would be preserving independent technical challenge without turning limited specialist capacity into an indefinite release queue."
      },
      {
       "text": "Monitoring should therefore cover access timing, verified findings and remedies, decisions and appeals, update reviews, incidents, costs and delays by developer type; an independent review after roughly two years of operation could reconsider thresholds and continuation."
      }
     ]
    ]
   },
   {
    "key": "not_known",
    "heading": "What is not known",
    "summary": null,
    "items": [
     {
      "bullets": [
       [
        {
         "text": "How much expected serious UK harm comes from models a workable threshold would capture, rather than smaller systems or unsafe downstream uses?"
        }
       ],
       [
        {
         "text": "What timely evidence and remedial action would prior permission add beyond binding access, testing and security duties with a prohibition power?"
        }
       ],
       [
        {
         "text": "Which evaluation and decision rules best balance missed dangers, unnecessary restrictions and uncertainty after models or deployments change?"
        }
       ],
       [
        {
         "text": "Can real notification, access and enforcement obligations reach overseas providers and open releases, and what relocation or substitution would follow?"
        }
       ],
       [
        {
         "text": "What would an operational regime cost government, developers and users, including delayed benefits, and would those burdens be justified by independently verified safety changes?"
        }
       ]
      ]
     }
    ]
   }
  ],
  "tables": {
   "tried": {
    "columns": [
     "Place",
     "Period",
     "What was done",
     "State now",
     "Evaluated by"
    ],
    "rows": [
     {
      "cells": [
       "California, United States",
       "Testing rules introduced 2014; rules examined effective April 2021",
       "Separate autonomous-vehicle public-road testing and deployment permits, with change control and suspension",
       "In force",
       "No outcome evaluation identified"
      ],
      "cite": 21,
      "cite_raw": "D067"
     },
     {
      "cells": [
       "European Union",
       "Act adopted 2024; appraisal of proposal in 2021",
       "High-risk-system conformity assessment; separate systemic-risk duties for general-purpose models",
       "Act in force; obligations are phased",
       "European Commission ex ante appraisal; RISE non-binding classification pilots, not a licensing evaluation"
      ],
      "cite": 9,
      "cite_raw": "D113"
     },
     {
      "cells": [
       "Northern Ireland",
       "Limited application described in 2025",
       "Product-related EU AI Act provisions through the Windsor Framework",
       "Limited application in force",
       "No evaluation identified"
      ],
      "cite": 20,
      "cite_raw": "D044"
     }
    ]
   },
   "here": {
    "columns": [
     "Condition",
     "In the United Kingdom",
     "Basis"
    ],
    "rows": [
     {
      "cells": [
       "Clear objective, tolerable risk and revisable boundary",
       "Not known",
       "No validated UK threshold or accepted licence decision rule; compute is an imperfect proxy"
      ],
      "cite": 1,
      "cite_raw": "B02"
     },
     {
      "cells": [
       "Technical evaluation foundation",
       "In place",
       "AISI testing relationships and Inspect infrastructure already operate"
      ],
      "cite": 2,
      "cite_raw": "B04"
     },
     {
      "cells": [
       "Timely compulsory, secure access",
       "Could be arranged",
       "Voluntary access exists; statutory powers and a secure access protocol would be needed"
      ],
      "cite": 3,
      "cite_raw": "B08"
     },
     {
      "cells": [
       "Independent licensing and enforcement authority",
       "Absent from the verified baseline",
       "Technical expertise does not itself confer refusal, inspection or suspension powers"
      ],
      "cite": 10,
      "cite_raw": "D012"
     },
     {
      "cells": [
       "Continuing supervision and sectoral links",
       "Could be arranged",
       "Incident capabilities and regulators exist; licence-specific change control does not"
      ],
      "cite": 5,
      "cite_raw": "D016"
     },
     {
      "cells": [
       "Reach over overseas provision and distributed weights",
       "Not known",
       "Jurisdiction, detection and practical control remain unresolved"
      ],
      "cite": 13,
      "cite_raw": "D019"
     },
     {
      "cells": [
       "Additional benefits exceeding costs and delay",
       "Not known",
       "No UK net-benefit estimate or comparison with binding duties and prohibition powers"
      ],
      "cite": 11,
      "cite_raw": "D052"
     }
    ]
   },
   "takes": {
    "columns": [
     "Requirement",
     "Assessment"
    ],
    "rows": [
     {
      "cells": [
       "Cost",
       "UK total not reported; public and private costs"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Time to set up",
       "18–36 months: illustrative planning assumption"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Time to effect",
       "First decisions onward; harm effects longer"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Workforce",
       "Scarce technical, security and regulatory specialists"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Who decides",
       "Parliament establishes powers; authority decides cases"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Dependencies",
       "Secure access, credible tests, enforceable reach"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Coordination",
       "AISI, NCSC, regulators, devolved and overseas bodies"
      ],
      "cite": null,
      "cite_raw": null
     },
     {
      "cells": [
       "Delivery complexity",
       "High: changing systems and incomplete assurance"
      ],
      "cite": null,
      "cite_raw": null
     }
    ]
   }
  },
  "sources": [
   {
    "source_id": "c2000000-0000-4000-8000-000000000001",
    "title": "B02",
    "year": null,
    "venue": null
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000002",
    "title": "B04",
    "year": null,
    "venue": null
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000003",
    "title": "B08",
    "year": null,
    "venue": null
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000004",
    "title": "Response to this report Third Report - Governance of artificial intelligence (AI)",
    "year": 2025,
    "venue": "UK Parliament Select Committee Publications"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000005",
    "title": "How are countries evaluating AI models?",
    "year": 2026,
    "venue": "Brookings Institution"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000006",
    "title": "Licensing AI is not the answer—but it contains the answers",
    "year": 2024,
    "venue": "Brookings Institution"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000007",
    "title": "The AI Maturity License Framework: A Responsibility-Assignment Model for Accountable AI Deployment",
    "year": 2026,
    "venue": "Zenodo (CERN European Organization for Nuclear Research)"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000008",
    "title": "On the AI Act’s Passage and Lessons for US Policymakers",
    "year": 2024,
    "venue": "New America"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000009",
    "title": "Article 3.7. Testing of Autonomous Vehicles",
    "year": 2021,
    "venue": "State of California"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000010",
    "title": "11th Report - Guardrails for growth: AI safety and security",
    "year": 2026,
    "venue": "UK Parliament Select Committee Publications"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000011",
    "title": "Letter to the Chair from Rt Hon Michelle Donelan MP, Secretary of State for Science, Innovation and Technology, Department for Science, Innovation and Technology, dated 2 November 2023",
    "year": 2023,
    "venue": "UK Parliament Select Committee Publications"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000012",
    "title": "In the UK's plans for AI, Brussels still looms large",
    "year": 2024,
    "venue": "Centre for European Reform"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000013",
    "title": "Challenges in assessing the impacts of regulation of Artificial Intelligence",
    "year": 2025,
    "venue": "Social Market Foundation"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000014",
    "title": "AI Licensing Comes Full Circle",
    "year": 2026,
    "venue": "Center for Strategic and International Studies"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000015",
    "title": "Legislation Details - Res 0746-2025",
    "year": 2026,
    "venue": "City of New York"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000016",
    "title": "Generative AI Governance Models",
    "year": 2025,
    "venue": "Bio-QI Journal"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000017",
    "title": "Correspondence with the Secretary of State and Chair relating to AI, dated 19 Dec 2024 & 13 February 25",
    "year": 2025,
    "venue": "UK Parliament Select Committee Publications"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000018",
    "title": "The Design, Development and Implementation of Bank Licensing Policies and Procedures in Zambia (1980-2000)",
    "year": 2003,
    "venue": "Journal of African Business"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000019",
    "title": "Overview of Implementation of Probabilistic-Risk-Assessment-Based Seismic Margin Analyses in Design Certification and Combined License Applications",
    "year": 2010,
    "venue": "ASME Pressure Vessels and Piping Conference (PVP)"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000020",
    "title": "COMMISSION STAFF WORKING DOCUMENT IMPACT ASSESSMENT ANNEXES Accompanying the Proposal for a Regulation of the European Parliament and of the Council LAYING DOWN HARMONISED RULES ON ARTIFICIAL INTELLIGENCE (ARTIFICIAL INTELLIGENCE ACT) AND AMENDING CERTAIN UNION LEGISLATIVE ACTS",
    "year": 2021,
    "venue": "Österreichisches Parlament"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000021",
    "title": "California’s Autonomous Vehicles Testing Progam",
    "year": 2018,
    "venue": "State of California"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000022",
    "title": "Risk Classification Analysis Service for the EU AI Act",
    "year": 2025,
    "venue": "Sveriges Forskningsinstitut"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000023",
    "title": "China Generative AI Filing Registry: City-Level Panel and App-Model Invocation Network, 2023-2026",
    "year": 2026,
    "venue": "Zenodo (CERN European Organization for Nuclear Research)"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000024",
    "title": "Evaluating Frontier Models for Dangerous Capabilities",
    "year": 2024,
    "venue": "arXiv"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000025",
    "title": "Sabotage Evaluations for Frontier Models",
    "year": 2024,
    "venue": "arXiv"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000026",
    "title": "AI regulation: a pro-innovation approach",
    "year": 2023,
    "venue": "The UK Government"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000027",
    "title": "FLI Recommendations for the AI Research, Innovation, and Accountability Act of 2023",
    "year": null,
    "venue": "Future of Life Institute"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000028",
    "title": "Developing a Framework for Secure Third-Party Access to Frontier AI",
    "year": 2026,
    "venue": "The Royal United Services Institute"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000029",
    "title": "British Academy & Office for AI Roundtable: AI Governance and Regulation – Summary",
    "year": 2022,
    "venue": "British Academy"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000030",
    "title": "California’s AI Reforms Scare All Developers, Not Just Big Tech",
    "year": 2024,
    "venue": "Tech Policy Press (TPP)"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000031",
    "title": "‘The Frontier AI Bill and…?’: Briefing Paper",
    "year": 2025,
    "venue": "Demos - UK"
   },
   {
    "source_id": "c2000000-0000-4000-8000-000000000032",
    "title": "AGIDY academy",
    "year": 2026,
    "venue": "Government of Italy"
   }
  ]
 },
 "boiler_lanes": [
  {
   "lane": "effects",
   "searches": [
    {
     "source": "openalex",
     "query": "heating bans review",
     "why": "Find reviews of prohibitions and their measured effects."
    },
    {
     "source": "openalex",
     "query": "boiler regulations review",
     "why": "Find syntheses covering related installation standards."
    },
    {
     "source": "openalex",
     "query": "boiler ban evaluation",
     "why": "Find evaluations of installation bans."
    },
    {
     "source": "openalex",
     "query": "heating prohibition emissions",
     "why": "Find studies estimating emissions impacts."
    },
    {
     "source": "openalex",
     "query": "boiler ban",
     "why": "Find studies published in the last three years."
    },
    {
     "source": "openalex",
     "query": "heating regulation adoption",
     "why": "Find recent evidence on substitution and uptake."
    }
   ]
  },
  {
   "lane": "schemes",
   "searches": [
    {
     "source": "openalex",
     "query": "Denmark boiler ban",
     "why": "Find evaluations of the Danish lead."
    },
    {
     "source": "openalex",
     "query": "Denmark oil boiler ban impact assessment evaluation",
     "why": "Find official appraisals, implementation details and evaluations."
    },
    {
     "source": "openalex",
     "query": "Netherlands gas connection ban",
     "why": "Find evaluations of the Dutch new-build connection prohibition."
    },
    {
     "source": "openalex",
     "query": "Netherlands gas connection ban new buildings appraisal evaluation",
     "why": "Check the scheme and find official appraisals and evaluations."
    },
    {
     "source": "openalex",
     "query": "Scotland build heat standard",
     "why": "Find evaluations of Scotland's new-build standard."
    },
    {
     "source": "openalex",
     "query": "Scotland New Build Heat Standard impact assessment evaluation",
     "why": "Find the official appraisal, amendments and implementation evidence."
    }
   ]
  },
  {
   "lane": "here",
   "searches": [
    {
     "source": "openalex",
     "query": "fossil fuel boiler installation ban consultation",
     "why": "Find UK and devolved proposals and consultations."
    },
    {
     "source": "openalex",
     "query": "boiler phase out parliamentary committee",
     "why": "Find parliamentary scrutiny and committee reports."
    },
    {
     "source": "openalex",
     "query": "clean heat boiler replacement impact assessment",
     "why": "Find government appraisals of replacement restrictions."
    },
    {
     "source": "openalex",
     "query": "new homes fossil heating standards consultation",
     "why": "Compare new-build proposals across the UK nations."
    },
    {
     "source": "openalex",
     "query": "local heat decarbonisation boiler phase out pilots",
     "why": "Find local pilots and relevant delivery experience."
    },
    {
     "source": "openalex",
     "query": "boiler ban industry consumer charity responses",
     "why": "Find stakeholder positions and consultation responses."
    },
    {
     "source": "openalex",
     "query": "Scotland fossil heating prohibition withdrawn",
     "why": "Trace the dropped proposal and subsequent policy position."
    }
   ]
  },
  {
   "lane": "delivery",
   "searches": [
    {
     "source": "openalex",
     "query": "boiler replacement ban enforcement exemptions powers",
     "why": "Identify legal powers, exemptions and enforcement responsibilities."
    },
    {
     "source": "openalex",
     "query": "heat pump installer workforce training capacity",
     "why": "Assess staffing, skills and supply-chain constraints."
    },
    {
     "source": "openalex",
     "query": "heating replacement costs households grid upgrades",
     "why": "Find household, network and system cost estimates."
    },
    {
     "source": "openalex",
     "query": "boiler phase out implementation timetable transition",
     "why": "Find lead times, transition arrangements and practical lessons."
    },
    {
     "source": "openalex",
     "query": "heat pump installation barriers",
     "why": "Find evidence on physical and organisational delivery barriers."
    },
    {
     "source": "openalex",
     "query": "building standards enforcement compliance heating",
     "why": "Find inspection, registration and compliance experience."
    },
    {
     "source": "openalex",
     "query": "retrofit failures consumer protection remediation",
     "why": "Identify installation failures, redress and remediation costs."
    }
   ]
  },
  {
   "lane": "against",
   "searches": [
    {
     "source": "openalex",
     "query": "boiler ban effectiveness",
     "why": "Find null or weaker-than-expected effects as well as positive results."
    },
    {
     "source": "openalex",
     "query": "heating transition inequality",
     "why": "Find distributional harms and affordability evidence."
    },
    {
     "source": "openalex",
     "query": "heating regulation rebound",
     "why": "Find unintended behavioural and emissions effects."
    },
    {
     "source": "openalex",
     "query": "boiler ban repeal delay abandoned",
     "why": "Find reversals, postponements and their stated reasons."
    },
    {
     "source": "openalex",
     "query": "fossil heating ban objections rural off grid",
     "why": "Find objections concerning rural households and limited alternatives."
    },
    {
     "source": "openalex",
     "query": "boiler replacement mandate fuel poverty critique",
     "why": "Find critiques of costs, fairness and consumer protection."
    }
   ]
  },
  {
   "lane": "relatives",
   "searches": [
    {
     "source": "openalex",
     "query": "heating efficiency standards evaluation",
     "why": "Find evidence from minimum standards that exclude noncompliant heating products."
    },
    {
     "source": "openalex",
     "query": "gas connection prohibition new buildings evaluation",
     "why": "Find lessons from restricting the enabling infrastructure."
    },
    {
     "source": "openalex",
     "query": "refrigerant equipment phaseout installation enforcement",
     "why": "Find evidence on prohibiting installation of equipment using specified refrigerants."
    },
    {
     "source": "openalex",
     "query": "incandescent bulb ban evaluation",
     "why": "Find an energy-field product prohibition and substitution evidence."
    },
    {
     "source": "openalex",
     "query": "leaded petrol ban evaluation",
     "why": "Find transport-field evidence on prohibited products and substitution."
    },
    {
     "source": "openalex",
     "query": "tobacco flavour ban implementation evaluation",
     "why": "Find public-health lessons on prohibited sales and enforcement."
    },
    {
     "source": "openalex",
     "query": "asbestos ban compliance",
     "why": "Find occupational-safety lessons on banning new use while managing a legacy stock."
    },
    {
     "source": "openalex",
     "query": "single use plastics ban enforcement evaluation",
     "why": "Find environmental-policy lessons on exemptions, substitution and compliance."
    }
   ]
  }
 ],
 "report": {
  "sections": {
   "Summary": [
    [
     {
      "text": "Two options would add obligations to current grants, retrofit support and efficiency requirements: a boiler ban would prohibit new and replacement gas and oil boilers; standards at sale would require inefficient owner-occupied homes to improve when ownership changes.",
      "cites": [
       1,
       2,
       3
      ]
     },
     {
      "text": "Their central difference is the decision they change: the boiler ban targets fossil-fuel replacement, while the sale standard targets heat demand and investment at a property transaction.",
      "cites": [
       1,
       2,
       4
      ]
     },
     {
      "text": "Restrictions on fossil heating operate in several countries, but their additional emissions effects are poorly measured; the closest sale obligation, in Flanders, has demonstrated a price response, not verified carbon savings.",
      "cites": [
       5,
       6,
       7
      ]
     },
     {
      "text": "A boiler ban could make a moderate additional contribution by 2050; a sale standard is more likely to make a small contribution by 2035, with both size judgements uncertain."
     },
     {
      "text": "Those different horizons do not support a direct size ranking."
     },
     {
      "text": "Neither obligation itself supplies finance or delivery capacity."
     },
     {
      "text": "We found no credible UK-wide estimate for either option’s additional emissions savings, total costs or distributional effects; affordability, reliable verification and installation quality would determine whether their promise is realised."
     }
    ]
   ],
   "The options side by side": [
    [
     {
      "text": "Boiler ban: four relevant restrictions in four countries, no identified evaluations; standards at sale: one direct scheme in one country, with a price evaluation, plus evaluated rental relatives.",
      "cites": [
       3,
       5,
       7,
       8,
       9,
       10,
       11
      ]
     }
    ]
   ],
   "How the options differ": [
    [
     {
      "text": "The boiler ban directly addresses fossil-heating dependence; standards at sale address heat loss and investment incentives, but a better cost-based rating can still favour gas.",
      "cites": [
       1,
       4
      ]
     },
     {
      "text": "The ban is therefore clearly stronger as a rule against another fossil-boiler installation; the sale standard is more directly targeted at reducing heat demand."
     },
     {
      "text": "Neither directly resolves electricity’s price disadvantage, upfront affordability or inadequate workmanship."
     }
    ],
    [
     {
      "text": "Under a ban, owners and landlords initially finance replacement systems; tenants may face rent or bill changes, and taxpayers or billpayers may fund support and networks.",
      "cites": [
       1,
       12,
       13
      ]
     },
     {
      "text": "At sale, the seller or buyer initially pays, depending on liability; Flanders’ approximately 2% relative discount shifted some burden towards sellers without establishing that buyers could afford the work.",
      "cites": [
       7
      ]
     },
     {
      "text": "We found no comparable total-cost estimates, so neither can be labelled cheaper."
     }
    ],
    [
     {
      "text": "Both accumulate effects gradually: a ban waits for installations or replacements; a sale standard waits for transactions and, under a buyer deadline, subsequent work.",
      "cites": [
       1,
       3
      ]
     },
     {
      "text": "Breakdown makes the ban’s delivery more urgent; a buyer deadline offers planning time but requires follow-up enforcement."
     },
     {
      "text": "A seller-before-completion rule instead risks delaying moves by owners unable to fund improvements."
     }
    ]
   ],
   "If one thing matters most": [
    {
     "bullets": [
      [
       {
        "text": "If speed matters most, neither delivers an immediate stock-wide change; start dates, replacement cycles and buyer deadlines need a common-horizon appraisal."
       }
      ],
      [
       {
        "text": "If certainty of effect matters most, neither has demonstrated attributable UK carbon savings; Flanders’ measured price response does not establish emissions effectiveness.",
        "cites": [
         5,
         6,
         7,
         11
        ]
       }
      ],
      [
       {
        "text": "If preventing fossil lock-in matters most, the boiler ban directly removes that installation choice; a sale standard need not change the heating fuel.",
        "cites": [
         1,
         4
        ]
       }
      ],
      [
       {
        "text": "If preserving freedom to move matters most, a buyer deadline avoids making completed improvements a precondition of sale, but transfers financing and compliance risks to buyers."
       }
      ]
     ]
    }
   ],
   "Together or instead": [
    [
     {
      "text": "The options could operate together: fabric improvements reduce heat demand, while a replacement rule changes the heat source."
     },
     {
      "text": "They overlap where sale-triggered work includes a heating upgrade, and both overlap with improvements already induced by grants and existing standards."
     },
     {
      "text": "Their savings cannot simply be added: additionality, sequencing and the emissions remaining after the first intervention change the second intervention’s effect."
     },
     {
      "text": "Combined demand would also draw on shared finance, assessment and installation capacity."
     }
    ]
   ],
   "Questions for the decision": [
    {
     "bullets": [
      [
       {
        "text": "Which outcome should lead appraisal: lower heat demand, fewer fossil installations, or both—and by what common date?"
       }
      ],
      [
       {
        "text": "Would the ban cover fossil components of hybrids, and how narrow should technical and cost exemptions be?"
       }
      ],
      [
       {
        "text": "Would sale liability fall on sellers before completion or buyers afterwards, and what deadline would protect mobility?"
       }
      ],
      [
       {
        "text": "Who should fund compliance and protect low-income owners and tenants where grants, credit or price discounts are insufficient?"
       }
      ],
      [
       {
        "text": "What capacity, emergency heat, inspection and redress must exist before obligations commence?"
       }
      ],
      [
       {
        "text": "Which four-nation legal arrangements and rating metrics would make compliance enforceable and aligned with carbon reduction?"
       }
      ]
     ]
    }
   ],
   "What is not known": [
    {
     "bullets": [
      [
       {
        "text": "How much additional, persistent UK carbon saving would each deliver against current policy?"
       }
      ],
      [
       {
        "text": "What would households, taxpayers and billpayers pay, and who would experience hardship?"
       }
      ],
      [
       {
        "text": "How many covered decisions would become verified improvements rather than exemptions, repairs, anticipatory installations or non-compliance?"
       }
      ]
     ]
    },
    [
     {
      "text": "Neither exact UK-wide option has been tried. A first boiler-rule test would need to demonstrate additional low-carbon replacements without unacceptable heating interruption or hardship, using comparable support in earlier- and later-start areas."
     },
     {
      "text": "A buyer-deadline sale test would need to demonstrate additional verified upgrades and measured emissions reductions while tracking prices, delayed sales, costs and defects; it would not test a pre-sale prohibition."
     }
    ]
   ],
   "Options not assessed": [
    {
     "bullets": [
      [
       {
        "text": "None listed."
       }
      ]
     ]
    },
    [
     {
      "text": "Options outside these two assessments cannot be compared here."
     }
    ]
   ]
  },
  "sources": [
   {
    "source_id": "c3000000-0000-4000-8000-000000000001",
    "title": "Phasing out the installation of fossil fuel heating in homes off the gas grid",
    "year": 2021,
    "venue": "The UK Government"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000002",
    "title": "Boiler Upgrade Scheme and certification requirements for clean heat schemes",
    "year": 2025,
    "venue": "The UK Government"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000003",
    "title": "Correspondence from the Department for Energy, Security and Net Zero in relation to Government response to the consultation on proposed amendments to the boiler upgrade scheme, dated 14 March 2024",
    "year": 2024,
    "venue": "UK Parliament Select Committee Publications"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000004",
    "title": "Delivering net zero for Scotland's buildings - Heat in Buildings Bill: consultation analysis",
    "year": 2026,
    "venue": "The Scottish Government"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000005",
    "title": "International heat and energy efficiency policy review",
    "year": 2023,
    "venue": "ClimateXChange"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000006",
    "title": "Decarbonising existing buildings with heat pumps – Early evidence and policy analysis for Switzerland",
    "year": 2026,
    "venue": "PLOS Climate"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000007",
    "title": "Publications on distributional impacts and their management across the Swiss regions and municipalities. Deliverable Report 8.6 for the SWEET EDGE Project",
    "year": 2024,
    "venue": "Archive ouverte UNIGE (University of Geneva)"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000008",
    "title": "New Build Heat Standard 2024: island communities impact assessment",
    "year": 2023,
    "venue": "The Scottish Government"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000009",
    "title": "Consultation - ban on heating with mineral oil",
    "year": 2016,
    "venue": "Regjeringa.no"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000010",
    "title": "Oil-free",
    "year": 2019,
    "venue": "Trondheim kommune"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000011",
    "title": "Proposed amendments to the Boiler Upgrade Scheme Regulations",
    "year": 2023,
    "venue": "The UK Government"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000012",
    "title": "Banning new gas boilers as a no-regret mitigation option",
    "year": 2025,
    "venue": "Nature Communications"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000013",
    "title": "New Build Heat Standard 2024: fairer Scotland duty assessment",
    "year": 2023,
    "venue": "The Scottish Government"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000014",
    "title": "Improving boiler standards and efficiency",
    "year": 2022,
    "venue": "The UK Government"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000015",
    "title": "Written evidence submitted by: Heat Networks Industry Council (BAE0020)",
    "year": 2026,
    "venue": "UK Parliament Select Committee Publications"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000016",
    "title": "DHH0098 - Decarbonising heat in homes",
    "year": 2021,
    "venue": "UK Parliament Select Committee Publications"
   },
   {
    "source_id": "c3000000-0000-4000-8000-000000000017",
    "title": "Exploring Barriers to Residential Heat Pump Adoption: A UK Case Study of User Behaviour",
    "year": 2026,
    "venue": "Energies"
   }
  ]
 }
};
