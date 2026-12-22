import { Fragment, type ReactNode } from "react";
import { Link } from "react-router";

import { scrub } from "../../../lib/scrub";
import { BulletList } from "../../../ui/brand/BulletList";
import { cn } from "../../../ui/brand/cn";
import { ExternalLink } from "../../../ui/brand/ExternalLink";
import { PROSE_LINK_CLASS } from "../../../ui/brand/inlineActions";
import { CAPTION_LABEL_CLASS } from "../../../ui/brand/label";

type Block =
  | { kind: "p" | "h" | "code"; text: string }
  | { kind: "ul" | "ol"; items: string[] }
  | { kind: "table"; head: string[]; rows: string[][] };

const HEADING = /^#{1,6}\s+(.*)$/;
const BULLET = /^\s*[-*+]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;
const FENCE = /^\s*```/;
const TABLE_RULE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;

/** A table row's cells, without the outer pipes. */
const cells = (line: string) => line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());

/** Whether a line opens a block other than a paragraph. */
const opensBlock = (line: string, next: string | undefined) =>
  HEADING.test(line) || BULLET.test(line) || NUMBERED.test(line) || FENCE.test(line) || (line.includes("|") && TABLE_RULE.test(next ?? ""));

/** The answer's blocks: headings, lists, tables, code and paragraphs, split on blank lines. */
function blocks(text: string): Block[] {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const out: Block[] = [];
  for (let at = 0; at < lines.length; ) {
    const line = lines[at];
    if (line.trim() === "") {
      at += 1;
    } else if (FENCE.test(line)) {
      const body: string[] = [];
      for (at += 1; at < lines.length && !FENCE.test(lines[at]); at += 1) body.push(lines[at]);
      out.push({ kind: "code", text: body.join("\n") });
      at += 1;
    } else if (HEADING.test(line)) {
      out.push({ kind: "h", text: HEADING.exec(line)?.[1] ?? "" });
      at += 1;
    } else if (BULLET.test(line) || NUMBERED.test(line)) {
      const marker = BULLET.test(line) ? BULLET : NUMBERED;
      const items: string[] = [];
      // An indented line that is not an item carries on the item before it.
      for (; at < lines.length && (marker.test(lines[at]) || (/^\s+\S/.test(lines[at]) && items.length > 0)); at += 1) {
        const item = marker.exec(lines[at]);
        if (item !== null) items.push(item[1]);
        else items[items.length - 1] += `\n${lines[at].trim()}`;
      }
      out.push({ kind: marker === BULLET ? "ul" : "ol", items });
    } else if (line.includes("|") && TABLE_RULE.test(lines[at + 1] ?? "")) {
      const head = cells(line);
      const rows: string[][] = [];
      for (at += 2; at < lines.length && lines[at].includes("|"); at += 1) rows.push(cells(lines[at]));
      out.push({ kind: "table", head, rows });
    } else {
      const body = [line.trimEnd()];
      for (at += 1; at < lines.length && lines[at].trim() !== "" && !opensBlock(lines[at], lines[at + 1]); at += 1) {
        body.push(lines[at].trimEnd());
      }
      out.push({ kind: "p", text: body.join("\n") });
    }
  }
  return out;
}

/** The inline marks, tried left to right and not nested but for bold and links: `code`, **bold**, *italic*, [words](address). */
const MARK =
  /`([^`\n]+)`|\*\*(?=\S)(.+?)(?<=\S)\*\*|__(?=\S)(.+?)(?<=\S)__|\*(?=\S)([^*\n]+?)(?<=\S)\*|(?<!\w)_(?=\S)([^_\n]+?)(?<=\S)_(?!\w)|\[([^\]\n]+)\]\(([^)\s]+)\)/g;

/** One line's words with their marks. A link inside the app opens here; one to the web opens in a new tab; any other address stays as words. */
function inline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let end = 0;
  for (const match of text.matchAll(MARK)) {
    const at = match.index ?? 0;
    if (at > end) out.push(text.slice(end, at));
    const [, code, bold, boldAlt, italic, italicAlt, words, href] = match;
    if (code !== undefined) out.push(<code key={at}>{code}</code>);
    else if (bold !== undefined || boldAlt !== undefined) out.push(<strong key={at} className="font-semibold">{inline(bold ?? boldAlt)}</strong>);
    else if (italic !== undefined || italicAlt !== undefined) out.push(<em key={at}>{italic ?? italicAlt}</em>);
    else if (href.startsWith("/"))
      out.push(
        <Link key={at} to={href} className={PROSE_LINK_CLASS}>
          {inline(words)}
        </Link>,
      );
    else if (/^https?:\/\//.test(href))
      out.push(
        <ExternalLink key={at} href={href} className={PROSE_LINK_CLASS}>
          {inline(words)}
        </ExternalLink>,
      );
    else out.push(words);
    end = at + match[0].length;
  }
  if (end < text.length) out.push(text.slice(end));
  return out.map((node, index) => <Fragment key={index}>{node}</Fragment>);
}

/**
 * The Policy Agent's answer, its Markdown drawn in the Agent tab's reading
 * language: Lead prose at the reading measure, headings in Navy, the report's
 * blue square bullets, and tables in the sources table's frame. A table wider
 * than the column scrolls inside it.
 *
 * Args:
 *   text: The answer, in Markdown.
 */
export function AgentMarkdown({ text }: { text: string }) {
  return (
    <div className="max-w-prose-measure space-y-4 text-lead text-ink">
      {blocks(scrub(text)).map((block, index) => {
        switch (block.kind) {
          case "h":
            return (
              <p key={index} className="pt-2 font-bold text-navy">
                {inline(block.text)}
              </p>
            );
          case "ul":
            return <BulletList key={index} items={block.items.map((item) => <span className="whitespace-pre-wrap">{inline(item)}</span>)} />;
          case "ol":
            return (
              <ol key={index} className="list-decimal space-y-3 pl-6 marker:text-grey">
                {block.items.map((item, at) => (
                  <li key={at} className="whitespace-pre-wrap pl-1">
                    {inline(item)}
                  </li>
                ))}
              </ol>
            );
          case "code":
            return (
              <pre key={index} className="overflow-x-auto border border-line bg-paper-2 p-3 text-meta">
                <code>{block.text}</code>
              </pre>
            );
          case "table":
            return (
              <div key={index} className="overflow-x-auto">
                <table className="w-full border-y border-line text-left text-meta">
                  <thead>
                    <tr className="border-b border-line">
                      {block.head.map((cell, at) => (
                        <th key={at} scope="col" className={cn(CAPTION_LABEL_CLASS, "py-2 pr-4 align-bottom")}>
                          {inline(cell)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {block.rows.map((row, at) => (
                      <tr key={at}>
                        {row.map((cell, column) => (
                          <td key={column} className="py-2 pr-4 align-top">
                            {inline(cell)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          default:
            return (
              <p key={index} className="whitespace-pre-wrap">
                {inline(block.text)}
              </p>
            );
        }
      })}
    </div>
  );
}
