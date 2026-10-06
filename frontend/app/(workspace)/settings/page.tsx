import type { Metadata } from "next";

import { LlmSettingsView } from "@/components/settings/llm-settings-view";
import { AdminGuard } from "@/components/shell/admin-guard";
import { PageContainer } from "@/components/shell/page-container";

export const metadata: Metadata = { title: "Settings" };

export default function SettingsPage() {
  return (
    <PageContainer>
      <AdminGuard>
        <LlmSettingsView />
      </AdminGuard>
    </PageContainer>
  );
}
