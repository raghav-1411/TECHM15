import { Badge } from "@/components/ui/badge";

export function PageHeader({
  title,
  description,
  demo,
  actions,
}: {
  title: string;
  description?: string;
  demo?: boolean;
  actions?: React.ReactNode;
}) {
  return (
    <div className="mb-8 flex flex-wrap items-start justify-between gap-4">
      <div className="max-w-3xl">
        <div className="flex items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight text-foreground-strong md:text-3xl">{title}</h1>
          {demo && <Badge variant="demo">Demo data</Badge>}
        </div>
        {description && <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex items-center gap-2.5">{actions}</div>}
    </div>
  );
}
