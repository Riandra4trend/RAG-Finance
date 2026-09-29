import type { Metadata } from "next";

import { ResourceDetailView } from "@/components/resources/resource-detail-view";

export const metadata: Metadata = { title: "Resource" };

export default async function ResourcePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ResourceDetailView key={id} id={id} />;
}
