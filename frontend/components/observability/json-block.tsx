/** Collapsible raw JSON, for trace keys the typed panels do not show. Rendered as text only. */
export function JsonBlock({ label, value }: { label: string; value: unknown }) {
  return (
    <details className="rounded-lg border bg-card">
      <summary className="focus-ring cursor-pointer select-none rounded-lg px-4 py-2.5 text-sm font-medium">{label}</summary>
      <pre className="max-h-96 overflow-auto border-t px-4 py-3 text-xs leading-5">{JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}
