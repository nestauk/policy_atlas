import { scrub } from "../../lib/scrub";
import { cn } from "../../ui/brand/cn";
import { optionStatusLines } from "../../ui/brand/measures";

type StatusFields = Parameters<typeof optionStatusLines>[0];

/**
 * An option's status against the measures already in place, after its
 * description, on the longlist row, the shortlist row and the option card: the status line,
 * what would be new, and where else it is in place. Plain Body words with
 * the lead words in Navy; no tone, since a status is not a verdict on the
 * option.
 *
 * Args:
 *   option: The option's status fields.
 *   muted: Grey words, for an excluded row.
 *   className: The surface's seat.
 */
export function OptionStatusLines({
  option,
  muted = false,
  className,
}: {
  option: StatusFields;
  muted?: boolean;
  className?: string;
}) {
  const lines = optionStatusLines(option);
  if (lines.length === 0) return null;
  return (
    <div className={cn("max-w-[44em] space-y-0.5 text-body", muted ? "text-grey" : "text-ink", className)}>
      {lines.map((line, index) => (
        <p key={index} className={cn(line.quiet && "text-grey")}>
          {line.lead !== null && <span className={cn("font-semibold", !muted && "text-navy")}>{scrub(line.lead)}:</span>}
          {line.lead !== null && line.text !== "" && " "}
          {scrub(line.text)}
        </p>
      ))}
    </div>
  );
}
