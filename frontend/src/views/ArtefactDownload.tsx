import { DownloadMenu } from "./DownloadMenu";
import {
  artefactMarkdown,
  downloadFilename,
  triggerTextDownload,
} from "./artefactPresentation";

/**
 * Report download: PDF via the existing print stylesheet, markdown as a
 * file. Word is skipped — it needs a library this slice does not add.
 * The Markdown is headed with the question, as the page is; the generated
 * title names the file.
 */
export function ArtefactDownload({
  artefact,
  question = null,
  onExport,
  markdown,
}: {
  artefact: Parameters<typeof artefactMarkdown>[0];
  /** The task's question, the page's title; null keeps the artefact's own. */
  question?: string | null;
  /** Called when the reader exports the report in either format. */
  onExport?: () => void;
  /** The file's text, when the page builds its own (the baseline). */
  markdown?: () => string;
}) {
  return (
    <DownloadMenu
      items={[
        // Expand handlers on sections listen for `beforeprint` and flushSync
        // their open state; print then captures the full report.
        {
          label: "PDF",
          onSelect: () => {
            onExport?.();
            window.print();
          },
        },
        {
          label: "Markdown",
          onSelect: () => {
            onExport?.();
            triggerTextDownload(
              downloadFilename(artefact.title, "md"),
              markdown?.() ?? artefactMarkdown(artefact, question),
              "text/markdown",
            );
          },
        },
      ]}
    />
  );
}
