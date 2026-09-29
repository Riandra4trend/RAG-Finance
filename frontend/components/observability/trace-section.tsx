"use client";

import { useId, type ReactNode } from "react";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

interface TraceSectionProps {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}

/** One step of a retrieval trace, as a titled card. */
export function TraceSection({ title, description, actions, children }: TraceSectionProps) {
  const titleId = useId();
  return (
    <section aria-labelledby={titleId}>
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle id={titleId}>{title}</CardTitle>
            {actions ? <div className="flex flex-wrap gap-2">{actions}</div> : null}
          </div>
          {description ? <p className="text-xs text-muted-foreground">{description}</p> : null}
        </CardHeader>
        <CardContent className="space-y-4">{children}</CardContent>
      </Card>
    </section>
  );
}
