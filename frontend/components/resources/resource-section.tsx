import type { ReactNode } from "react";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

interface ResourceSectionProps {
  /** Heading id; the detail page renders one of each section, so fixed ids are unique. */
  id: string;
  title: string;
  description?: ReactNode;
  children: ReactNode;
}

/** Titled card region used by every block of the resource detail page. */
export function ResourceSection({ id, title, description, children }: ResourceSectionProps) {
  return (
    <Card role="region" aria-labelledby={id}>
      <CardHeader>
        <CardTitle id={id}>{title}</CardTitle>
        {description ? <p className="text-xs text-muted-foreground">{description}</p> : null}
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}
