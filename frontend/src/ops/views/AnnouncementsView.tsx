import { Link, useNavigate } from "react-router";

import { useAuth } from "../../auth";
import { formatDate } from "../../lib/dates";
import { Figures } from "../../lib/figures";
import { formatCount } from "../../lib/format";
import { cn } from "../../ui/brand/cn";
import { PANE_LABEL_CLASS } from "../../ui/brand/label";
import { PageHeader, PagePrimary } from "../../ui/brand/PageHeader";
import {
  useAnnouncementDrafts,
  useAnnouncements,
  usePeople,
  type AnnouncementDraftSummary,
  type AnnouncementSummary,
} from "../api";
import { ago, facts } from "../format";
import { EmptyRows, FailedLine, Loading, ShowMoreFoot, TABLE_CLASS, TABLE_WRAP_CLASS, TD_CLASS, TH_CLASS, useShowMore } from "../ui";
import { KIND_WORDS, LIVE_MS, Marked } from "./announcementParts";

/** The list's Result cell: "N sent", "N sent · M failed", or "Sending: N of M" while rows wait. */
function result({ counts, created_at }: AnnouncementSummary) {
  const waiting = counts.pending > 0 || (counts.sending > 0 && Date.now() - Date.parse(created_at) < LIVE_MS);
  if (waiting) {
    const gets = counts.pending + counts.sending + counts.sent + counts.failed;
    return <Marked colour="yellow">{`Sending: ${formatCount(counts.sent)} of ${formatCount(gets)}`}</Marked>;
  }
  if (counts.failed > 0) {
    return <Marked colour="red">{facts(`${formatCount(counts.sent)} sent`, `${formatCount(counts.failed)} failed`)}</Marked>;
  }
  return <Marked colour="green">{`${formatCount(counts.sent)} sent`}</Marked>;
}

/** When, to the minute: "24 Nov, 10:12" ("24 Nov 2025, 10:12" before this year). */
export const when = (iso: string) => `${formatDate(iso, "short")}, ${formatDate(iso, "time")}`;

/** The drafts every operator can continue: subject, kind, and who last saved it when. */
function DraftsTable({ drafts, myName }: { drafts: AnnouncementDraftSummary[]; myName: string | undefined }) {
  const navigate = useNavigate();
  const { setList, ...more } = useShowMore(drafts, "");
  return (
    <>
      <div className={TABLE_WRAP_CLASS}>
        <table className={TABLE_CLASS} aria-label="Drafts">
          <thead>
            <tr>
              <th className={cn(TH_CLASS, "w-80 pl-4")}>Subject</th>
              <th className={cn(TH_CLASS, "w-36")}>Kind</th>
              <th className={cn(TH_CLASS, "w-72")}>Last edited</th>
            </tr>
          </thead>
          <tbody ref={setList}>
            {more.shown.map((row) => {
              const to = `/announcements/drafts/${row.draft_id}`;
              const name = row.updated_by_name === myName ? "You" : row.updated_by_name;
              return (
                <tr
                  key={row.draft_id}
                  onClick={() => navigate(to)}
                  className="cursor-pointer bg-paper transition-colors duration-150 hover:bg-blue-tint-2"
                >
                  <td className={cn(TD_CLASS, "pl-4")}>
                    <Link
                      to={to}
                      onClick={(event) => event.stopPropagation()}
                      className={cn(
                        "block truncate hover:text-blue hover:underline",
                        row.subject === "" ? "text-grey" : "font-semibold text-navy",
                      )}
                      title={row.subject === "" ? undefined : row.subject}
                    >
                      {row.subject === "" ? "(no subject)" : row.subject}
                    </Link>
                  </td>
                  <td className={TD_CLASS}>{KIND_WORDS[row.kind]}</td>
                  <td className={cn(TD_CLASS, "whitespace-nowrap")}>
                    <Figures text={name === null ? ago(row.updated_at) : facts(name, ago(row.updated_at))} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <ShowMoreFoot more={more} />
    </>
  );
}

/**
 * Emails (design annex § Announcements list): the drafts, when there are any,
 * then every email sent, newest first.
 */
export function AnnouncementsView() {
  const navigate = useNavigate();
  const auth = useAuth();
  const people = usePeople();
  const announcements = useAnnouncements();
  const drafts = useAnnouncementDrafts();
  const myName = people.data?.find((person) => person.user_id === auth.user?.sub)?.display_name;

  const rows = announcements.data?.items ?? [];
  const { setList, ...more } = useShowMore(rows, "");
  if (announcements.isPending || drafts.isPending) return <Loading />;
  // With no drafts the page is the sent list alone, without headings.
  const withDrafts = drafts.isError || drafts.data.length > 0;

  return (
    <>
      <PageHeader
        title="Emails"
        actions={<PagePrimary to="/announcements/new">New email</PagePrimary>}
      />
      <div className="mt-6">
        {withDrafts && (
          <section aria-labelledby="emails-drafts" className="mb-10">
            <h2 id="emails-drafts" className={cn(PANE_LABEL_CLASS, "mb-3")}>
              Drafts
            </h2>
            {drafts.isError ? (
              <FailedLine message="Could not load the drafts." onRetry={() => void drafts.refetch()} />
            ) : (
              <DraftsTable drafts={drafts.data} myName={myName} />
            )}
          </section>
        )}
        {withDrafts && (
          <h2 className={cn(PANE_LABEL_CLASS, "mb-3")}>
            Sent
          </h2>
        )}
        {announcements.isError ? (
          <FailedLine message="Could not load the emails." onRetry={() => void announcements.refetch()} />
        ) : (
          <div className={TABLE_WRAP_CLASS}>
            <table className={TABLE_CLASS} aria-label="Emails">
              <thead>
                <tr>
                  <th className={cn(TH_CLASS, "w-80 pl-4")}>Subject</th>
                  <th className={cn(TH_CLASS, "w-36")}>Kind</th>
                  <th className={cn(TH_CLASS, "w-56")}>Who</th>
                  <th className={cn(TH_CLASS, "w-32")}>Sent by</th>
                  <th className={cn(TH_CLASS, "w-36")}>When</th>
                  <th className={cn(TH_CLASS, "w-48")}>Result</th>
                </tr>
              </thead>
              <tbody ref={setList}>
                {more.shown.map((row) => (
                  <tr
                    key={row.announcement_id}
                    onClick={() => navigate(`/announcements/${row.announcement_id}`)}
                    className="cursor-pointer bg-paper transition-colors duration-150 hover:bg-blue-tint-2"
                  >
                    <td className={cn(TD_CLASS, "pl-4")}>
                      <Link
                        to={`/announcements/${row.announcement_id}`}
                        onClick={(event) => event.stopPropagation()}
                        className="block truncate font-semibold text-navy hover:text-blue hover:underline"
                        title={row.subject}
                      >
                        {row.subject}
                      </Link>
                    </td>
                    <td className={TD_CLASS}>{KIND_WORDS[row.kind]}</td>
                    <td className={cn(TD_CLASS, "truncate")} title={row.audience_summary}>
                      {row.audience_summary}
                    </td>
                    <td className={cn(TD_CLASS, "truncate")}>
                      {row.sent_by_name === null ? "—" : row.sent_by_name === myName ? "You" : row.sent_by_name}
                    </td>
                    <td className={cn(TD_CLASS, "whitespace-nowrap")}>
                      <Figures text={when(row.created_at)} />
                    </td>
                    <td className={cn(TD_CLASS, "whitespace-nowrap")}>{result(row)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {rows.length === 0 && <EmptyRows label="No emails yet." />}
          </div>
        )}
        {!announcements.isError && <ShowMoreFoot more={more} />}
      </div>
    </>
  );
}
