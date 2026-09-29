import type { Metadata } from "next";

import { LogDetailView } from "@/components/observability/log-detail-view";
import { AdminGuard } from "@/components/shell/admin-guard";
import { PageContainer } from "@/components/shell/page-container";

export const metadata: Metadata = { title: "Retrieval trace" };

export default async function RetrievalTracePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <PageContainer>
      <AdminGuard>
        <LogDetailView key={id} id={id} />
      </AdminGuard>
    </PageContainer>
  );
}
