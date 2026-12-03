import type { ReactNode } from "react";

import { Tooltip } from "../radix/Tooltip";
import { VERDICT_VAR } from "./verdictTones";

type Support = "strong" | "weak" | "mixed" | "refutes" | "not_about";
type BalanceSupport = Exclude<Support, "not_about">;

/** What a document says about a step, in words. */
export const SUPPORT_LABEL: Record<Support, string> = {
  strong: "Strongly supports",
  weak: "Weakly supports",
  mixed: "Mixed",
  refutes: "Refutes",
  not_about: "Not about this step",
};

/** The evidence balance's four columns, left to right. */
const BALANCE: readonly BalanceSupport[] = ["refutes", "mixed", "weak", "strong"];

/** A document placed on the balance: what it says about the step, and its weight. */
export interface Placed {
  support: string;
  weight: number;
}

/** Each column's documents, heaviest first; documents not about the step are left out. */
export function evidenceBalance<T extends Placed>(documents: T[]): { support: BalanceSupport; docs: T[] }[] {
  return BALANCE.map((support) => ({
    support,
    docs: documents.filter((doc) => doc.support === support).sort((a, b) => b.weight - a.weight),
  }));
}

/** Block colours: the verdict colours, weak support a lighter green. */
const BLOCK: Record<BalanceSupport, { background: string; opacity?: number }> = {
  refutes: { background: VERDICT_VAR.against },
  mixed: { background: VERDICT_VAR.not_sure_mixed },
  weak: { background: VERDICT_VAR.supported, opacity: 0.55 },
  strong: { background: VERDICT_VAR.supported },
};
/** Pixels of block height per unit of weight (one strong, fully relevant study). */
const PX_PER_WEIGHT = 40;

/**
 * The evidence balance: four columns, Refutes to Strongly supports, each
 * document a block whose height is proportional to its weight. Hovering or
 * focusing a block shows its document as the caller's `detail` draws it;
 * clicking it calls `onOpen`.
 */
export function EvidenceBalance<T extends Placed>({ documents, detail, onOpen }: { documents: T[]; detail: (doc: T) => ReactNode; onOpen: (doc: T) => void }) {
  const columns = evidenceBalance(documents);
  return (
    <div className="mt-2" role="group" aria-label={columns.map((col) => `${SUPPORT_LABEL[col.support]}: ${col.docs.length}`).join(", ")}>
      <div className="grid grid-cols-4 items-end gap-2">
        {columns.map((col) => (
          <div key={col.support} data-testid={`balance-${col.support}`} className="flex min-h-16 flex-col-reverse gap-[3px] border-b-2 border-line-2 pb-[3px]">
            {col.docs.map((doc, index) => (
              <Tooltip key={index} content={detail(doc)} className="max-w-sm text-body text-ink">
                <button
                  type="button"
                  data-testid="balance-block"
                  aria-label={`Open document ${index + 1} in ${SUPPORT_LABEL[col.support]}`}
                  onClick={() => onOpen(doc)}
                  className="block w-full cursor-pointer outline-offset-2 hover:brightness-90"
                  style={{ height: Math.max(4, Math.round(doc.weight * PX_PER_WEIGHT)), ...BLOCK[col.support] }}
                />
              </Tooltip>
            ))}
          </div>
        ))}
      </div>
      <div className="mt-1 grid grid-cols-4 gap-2 text-center text-meta text-grey" aria-hidden="true">
        {columns.map((col) => (
          <span key={col.support}>{SUPPORT_LABEL[col.support]}</span>
        ))}
      </div>
    </div>
  );
}
