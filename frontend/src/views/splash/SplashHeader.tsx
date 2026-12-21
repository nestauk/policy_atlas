import { Link } from "react-router";

import { FoldMarkAnimated } from "../../ui/brand/FoldMarkAnimated";

/**
 * The navy header of the signed-out site: the fold mark and the wordmark,
 * which link to the home page. The splash page and the public pages
 * (What's new, FAQ, privacy, terms) share it.
 *
 * Args:
 *   reducedMotion: True to hold the fold mark still (the splash page's
 *     Stop animation button). Left out, the reader's system setting decides.
 */
export function SplashHeader({ reducedMotion }: { reducedMotion?: boolean } = {}) {
  return (
    <header className="flex justify-center border-b border-white/15 bg-navy px-6 text-white">
      <div className="flex h-16 w-full max-w-[1180px] items-center gap-6">
        <Link to="/" className="flex min-w-0 items-center gap-1.25 text-white no-underline">
          <FoldMarkAnimated reducedMotion={reducedMotion} />
          <span className="whitespace-nowrap font-display text-heading font-extrabold tracking-[-0.02em]">
            Policy <b className="font-extrabold text-aqua">Atlas</b>
          </span>
        </Link>
      </div>
    </header>
  );
}
