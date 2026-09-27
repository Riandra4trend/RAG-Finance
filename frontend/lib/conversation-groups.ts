import type { ConversationSummary } from "@/types/api";

export interface ConversationGroup {
  label: "Today" | "Previous 7 days" | "Older";
  items: ConversationSummary[];
}

/** Group conversations by last update (newest first) into Today / Previous 7 days / Older. */
export function groupConversations(items: ConversationSummary[], now: Date = new Date()): ConversationGroup[] {
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const weekAgo = startOfToday - 7 * 24 * 60 * 60 * 1000;
  const groups: ConversationGroup[] = [
    { label: "Today", items: [] },
    { label: "Previous 7 days", items: [] },
    { label: "Older", items: [] },
  ];
  const sorted = [...items].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at));
  for (const item of sorted) {
    const time = Date.parse(item.updated_at);
    if (time >= startOfToday) groups[0].items.push(item);
    else if (time >= weekAgo) groups[1].items.push(item);
    else groups[2].items.push(item);
  }
  return groups.filter((group) => group.items.length > 0);
}
