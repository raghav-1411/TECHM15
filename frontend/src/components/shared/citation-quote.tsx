import { BadgeCheck, CircleAlert, Quote } from "lucide-react";
import Link from "next/link";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { Citation } from "@/types/api";

/** A verified evidence quote - the platform's core trust unit.
 *  Clicking navigates to the clause in the Contract Viewer. */
export function CitationQuote({ citation }: { citation: Citation }) {
  return (
    <Link
      href={`/contracts?clause=${encodeURIComponent(citation.clause_ref)}`}
      className="group block rounded-lg border border-border bg-card p-3 shadow-subtle transition-all hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-elevated"
    >
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
          <Quote className="h-3.5 w-3.5" />
        </span>
        <div className="min-w-0">
          <p className="font-mono font-semibold text-foreground-strong">{citation.clause_ref}</p>
          <p className="truncate">{citation.document || "table"} / p.{citation.page}</p>
        </div>
        <Tooltip>
          <TooltipTrigger asChild>
            <span className="ml-auto">
              {citation.verified ? (
                <BadgeCheck className="h-4 w-4 text-success" />
              ) : (
                <CircleAlert className="h-4 w-4 text-warning" />
              )}
            </span>
          </TooltipTrigger>
          <TooltipContent>
            {citation.verified
              ? "Grounding verified - this quote was string-matched against the source document."
              : "Pending verification."}
          </TooltipContent>
        </Tooltip>
      </div>
      <p className="mt-3 border-l-2 border-primary/30 pl-3 text-sm leading-relaxed text-foreground">
        "{citation.quote}"
      </p>
    </Link>
  );
}
