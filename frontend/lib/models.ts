import type { AppConfig, ModelOption } from "@/types/api";

export interface ModelGroup {
  provider: string;
  label: string;
  options: ModelOption[];
}

/** Model options grouped by provider, in the order the providers first appear (the server's order). */
export function groupModelOptions(options: readonly ModelOption[]): ModelGroup[] {
  const groups = new Map<string, ModelGroup>();
  for (const option of options) {
    const group = groups.get(option.provider);
    if (group) group.options.push(option);
    else groups.set(option.provider, { provider: option.provider, label: option.provider_label, options: [option] });
  }
  return [...groups.values()];
}

/**
 * Split a qualified model id `"<provider>:<model>"` on the first colon only (OpenRouter model
 * names contain ":" themselves). An unqualified name (older conversations) has no provider.
 */
export function splitModelId(id: string): { provider: string | null; model: string } {
  const index = id.indexOf(":");
  if (index <= 0) return { provider: null, model: id };
  return { provider: id.slice(0, index), model: id.slice(index + 1) };
}

/**
 * The model the chat sends: the user's choice while it is still offered, else the configured
 * default, else the first option. Null when no model is configured (or the config is loading).
 */
export function resolveChatModel(
  choice: string | null,
  config: Pick<AppConfig, "model_options" | "default_model"> | undefined,
): string | null {
  const options = config?.model_options ?? [];
  const offered = (id: string | null | undefined) => Boolean(id) && options.some((option) => option.id === id);
  if (choice && offered(choice)) return choice;
  if (config?.default_model && offered(config.default_model)) return config.default_model;
  return options[0]?.id ?? null;
}
