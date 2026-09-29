import type { Metadata } from "next";
import { Suspense } from "react";

import { LogsView } from "@/components/observability/logs-view";
import { AdminGuard } from "@/components/shell/admin-guard";
import { PageContainer } from "@/components/shell/page-container";

export const metadata: Metadata = { title: "Retrieval logs" };

export default function RetrievalLogsPage() {
  return (
    <PageContainer>
      <AdminGuard>
        {/* LogsView reads its filters from the URL (useSearchParams). */}
        <Suspense fallback={null}>
          <LogsView />
        </Suspense>
      </AdminGuard>
    </PageContainer>
  );
}
