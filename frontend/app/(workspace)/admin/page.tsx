import type { Metadata } from "next";

import { AdminDashboard } from "@/components/admin/admin-dashboard";
import { AdminGuard } from "@/components/shell/admin-guard";
import { PageContainer } from "@/components/shell/page-container";

export const metadata: Metadata = { title: "Admin dashboard" };

export default function AdminPage() {
  return (
    <PageContainer>
      <AdminGuard>
        <AdminDashboard />
      </AdminGuard>
    </PageContainer>
  );
}
