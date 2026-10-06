"use client";

import type { ReactNode } from "react";

import { Notice } from "@/components/admin/notice";
import { ConnectionList } from "@/components/settings/connection-list";
import { ModelPreferences } from "@/components/settings/model-preferences";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { useLlmSettings } from "@/hooks/use-api";

function Section({ title, description, children }: { title: string; description?: ReactNode; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <div className="space-y-0.5">
        <h2 className="font-serif text-lg font-semibold">{title}</h2>
        {description ? <p className="max-w-3xl text-sm text-muted-foreground">{description}</p> : null}
      </div>
      {children}
    </section>
  );
}

/** Settings page: LLM API keys per provider, and the default / fallback chat models. */
export function LlmSettingsView() {
  const settings = useLlmSettings();
  const header = (
    <PageHeader
      title="Settings"
      description="LLM providers, API keys and the models the chat can use. The chat model menu lists only providers that have a key."
    />
  );

  if (settings.isError && !settings.data) {
    return (
      <div className="space-y-6">
        {header}
        <ErrorState error={settings.error} onRetry={() => void settings.refetch()} title="Could not load the LLM settings" />
      </div>
    );
  }
  if (!settings.data) {
    return (
      <div className="space-y-6" aria-label="Loading settings">
        {header}
        <Skeleton className="h-72" />
        <Skeleton className="h-40" />
      </div>
    );
  }

  const data = settings.data;
  return (
    <div className="space-y-8">
      {header}
      {data.can_store_keys ? null : (
        <Notice tone="warning" title="API keys cannot be stored">
          Set <code className="font-mono text-xs">SECRET_KEY</code> in .env to store API keys, then restart the backend.
          Keys can still be tested.
        </Notice>
      )}

      <Section
        title="LLM providers & API keys"
        description="Add an API key per provider and pick the models to offer. Add several keys of the same provider to switch to the next one when a key runs out of quota."
      >
        <ConnectionList settings={data} />
      </Section>

      <Section title="Default model & fallbacks">
        {/* Remounts with the saved values whenever the server's preferences change. */}
        <ModelPreferences key={JSON.stringify([data.default_model, data.fallback_models])} settings={data} />
      </Section>
    </div>
  );
}
