import { useRef, type ReactNode } from "react";

import { useOpenAtTop } from "../../lib/openAtTop";
import { useDocumentTitle } from "../../lib/title";
import { PROSE_LINK_CLASS } from "../../ui/brand/inlineActions";
import { ContentsSidebar, MobileContents, type SidebarEntry } from "../ArtefactOutline";
import { ExternalLink } from "../../ui/brand/ExternalLink";

/**
 * Shared chrome for the public legal pages: a single prose column under
 * the app header, sized to the same measure as the rest of the product.
 * The page opens at its top, also when the reader comes from a link at the
 * foot of another page. With `contents`, the page has the report's contents
 * list: a sidebar at the left on a wide screen, and a closed "Contents" list
 * under the title on a phone.
 */
export function LegalPage({
  title,
  updated,
  contents,
  children,
}: {
  title: string;
  updated?: string;
  contents?: SidebarEntry[];
  children: ReactNode;
}) {
  useDocumentTitle(title);
  const titleRef = useRef<HTMLHeadingElement>(null);
  useOpenAtTop(titleRef, title);
  const page = (
    <main className="mx-auto w-full max-w-prose-measure px-6 py-10">
      <h1 ref={titleRef} tabIndex={-1} className="font-sans text-title font-extrabold text-navy outline-none">
        {title}
      </h1>
      {updated !== undefined && <p className="mt-2 text-meta text-grey">Last updated: {updated}</p>}
      {contents !== undefined && (
        <div className="mt-6">
          <MobileContents entries={contents} />
        </div>
      )}
      <div className="mt-8 space-y-8">{children}</div>
    </main>
  );
  if (contents === undefined) return page;
  return (
    <div className="mx-auto flex w-fit max-w-full md:pl-6">
      <ContentsSidebar entries={contents} className="md:top-6 md:mt-10 md:max-h-[calc(100svh-3rem)] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden" />
      {page}
    </div>
  );
}

/** Numbered section on a legal page. */
export function LegalSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <h2 className="font-sans text-heading font-semibold text-navy">{title}</h2>
      <div className="space-y-3 text-body text-ink">{children}</div>
    </section>
  );
}

/** Bullet list used by the privacy notice's exclusion and rights sections. */
export function LegalList({ children }: { children: ReactNode }) {
  return <ul className="list-disc space-y-2 pl-5">{children}</ul>;
}

/** Off-site privacy notices (AWS Cognito, Aurora, Bedrock). */
export function ExternalNoticeLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <ExternalLink href={href} className={PROSE_LINK_CLASS}>
      {children}
    </ExternalLink>
  );
}
