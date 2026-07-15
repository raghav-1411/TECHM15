import { Card, CardContent } from "@/components/ui/card";
import { cn } from "@/lib/utils";

export function StatCard({
  label,
  value,
  hint,
  icon: Icon,
  tone = "default",
}: {
  label: string;
  value: string | number;
  hint?: string;
  icon?: React.ElementType;
  tone?: "default" | "danger" | "warning" | "success";
}) {
  return (
    <Card className="group overflow-hidden hover:-translate-y-0.5 hover:border-border-strong hover:shadow-elevated">
      <CardContent className="p-5">
        <div className="flex items-center justify-between">
          <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">{label}</p>
          {Icon && (
            <span className={cn("flex h-8 w-8 items-center justify-center rounded-lg border", {
              "border-border bg-surface text-muted-foreground": tone === "default",
              "border-destructive/20 bg-destructive/10 text-destructive": tone === "danger",
              "border-warning/20 bg-warning/10 text-warning": tone === "warning",
              "border-success/20 bg-success/10 text-success": tone === "success",
            })}>
              <Icon className="h-4 w-4" />
            </span>
          )}
        </div>
        <p className="mt-3 text-3xl font-semibold tabular-nums tracking-tight text-foreground-strong">{value}</p>
        {hint && <p className="mt-1.5 text-xs leading-5 text-muted-foreground">{hint}</p>}
      </CardContent>
    </Card>
  );
}
