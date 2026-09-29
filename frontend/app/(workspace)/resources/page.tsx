import type { Metadata } from "next";
import { Suspense } from "react";

import { ResourcesView } from "@/components/resources/resources-view";
import { PageContainer } from "@/components/shell/page-container";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Resources" };

// ResourcesView keeps its filters in the URL (useSearchParams), which needs a Suspense boundary to prerender.
export default function ResourcesPage() {
  return (
    <Suspense
      fallback={
        <PageContainer>
          <Skeleton className="h-8 w-48" />
          <Skeleton className="h-40" />
        </PageContainer>
      }
    >
      <ResourcesView />
    </Suspense>
  );
}
