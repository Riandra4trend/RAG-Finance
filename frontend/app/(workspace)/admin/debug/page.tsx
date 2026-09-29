import type { Metadata } from "next";

import { DebugView } from "@/components/observability/debug-view";
import { AdminGuard } from "@/components/shell/admin-guard";
import { PageContainer } from "@/components/shell/page-container";

export const metadata: Metadata = { title: "Retrieval debug" };

export default function RetrievalDebugPage() {
  return (
    <PageContainer>
      <AdminGuard>
        <DebugView />
      </AdminGuard>
    </PageContainer>
  );
}
