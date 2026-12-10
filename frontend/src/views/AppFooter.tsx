import { createContext, useContext, type ReactNode } from "react";
import { Link } from "react-router";

import { cn } from "../ui/brand/cn";
import { ExternalLink } from "../ui/brand/ExternalLink";

/** Disclaimer shown on every workspace-level page, above the legal links. */
export const SITE_DISCLAIMER =
  "Policy Atlas is powered by AI and may make mistakes. The outputs are a synthesis of third-party evidence from academic and grey literature, they do not necessarily reflect the official views of Nesta. They are intended for informational purposes only and should be cross-referenced with primary sources before being used for decision-making.";

/** Nesta's standard one-line description, shown beside the logo. */
export const NESTA_TAGLINE =
  "Nesta is the research and innovation foundation that designs, tests and scales solutions for the biggest challenges of our time.";

/** Footer link: white and underlined, since colour alone cannot mark a link on navy. */
export const FOOTER_LINK = "w-max text-meta text-white underline hover:text-aqua";

/**
 * One more item for the footer's list of links, from the page that shows the
 * footer. The signed-in shell gives "Report a problem" (in-app feedback,
 * element E); a public page gives nothing.
 */
export const FooterActionContext = createContext<ReactNode>(null);

/**
 * Site footer in Nesta's standard style (the navy footer of Nesta's web
 * apps): logo, semibold tagline and the AI/Nesta disclaimer on the left, a
 * white rule, then What's new, the FAQ, Privacy policy, Terms of use and the page's own
 * item (`FooterActionContext`) on the right, with
 * the project page and the Substack on one line below them. On a narrow screen it is one column, the links last.
 * Its type is a step below the page's (Body and Meta), so it does not read
 * louder than the content above it. The splash page uses it too.
 *
 * Args:
 *   className: Optional class overrides (e.g. drop `mt-auto` when the parent
 *     already pins the footer inside a scroll pane).
 */
export function AppFooter({ className }: { className?: string } = {}) {
  const action = useContext(FooterActionContext);
  return (
    <footer
      className={cn(
        // Focus rings are white here: the house blue on navy is 1.7:1 (DESIGN.md, The Focus Rule).
        "mt-auto flex w-full shrink-0 flex-col gap-4 bg-navy px-6 py-8 text-white lg:flex-row lg:items-stretch lg:gap-0 lg:px-16 [&_:focus-visible]:outline-white",
        className,
      )}
    >
      <div className="flex max-w-prose-measure flex-col gap-4">
        {/* Master artwork from nesta.org.uk, never redrawn (PRODUCT.md). */}
        <img src="/brand/nesta-logo-white.svg" alt="Nesta" width={91} height={24} />
        <p className="text-body font-semibold text-pretty">{NESTA_TAGLINE}</p>
        <p className="text-meta">{SITE_DISCLAIMER}</p>
      </div>
      <div aria-hidden="true" className="my-4 mr-4 ml-16 hidden w-0.5 shrink-0 bg-white lg:block" />
      <div className="flex flex-wrap gap-x-8 gap-y-3 lg:flex-col lg:justify-center lg:py-4">
        <Link to="/whats-new" className={FOOTER_LINK}>
          What&apos;s new
        </Link>
        <Link to="/faq" className={FOOTER_LINK}>
          FAQ
        </Link>
        <Link to="/privacy" className={FOOTER_LINK}>
          Privacy policy
        </Link>
        <Link to="/terms" className={FOOTER_LINK}>
          Terms of use
        </Link>
        {action}
        <p className="text-meta">
          <ExternalLink href="https://www.nesta.org.uk/project/policy-atlas/" className={FOOTER_LINK}>
            Policy Atlas project page
          </ExternalLink>
          <span aria-hidden="true"> · </span>
          <ExternalLink href="https://substack.com/@policyatlas1" className={FOOTER_LINK}>
            Substack
          </ExternalLink>
        </p>
      </div>
    </footer>
  );
}
