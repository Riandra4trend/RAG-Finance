"use client";

import {
  Activity,
  Bug,
  FileSearch,
  Gauge,
  Library,
  MessageSquarePlus,
  MessagesSquare,
  Scale,
  Settings,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ComponentType } from "react";

import { ConversationList } from "@/components/shell/conversation-list";
import { ThemeToggle } from "@/components/shell/theme-toggle";
import { UserMenu } from "@/components/shell/user-menu";
import { Button } from "@/components/ui/button";
import { useIsAdmin } from "@/hooks/use-api";
import { cn } from "@/lib/utils";
import { useChat } from "@/providers/chat-provider";

interface NavItem {
  href: string;
  label: string;
  icon: ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" }>;
  match: (pathname: string) => boolean;
}

const NAV: NavItem[] = [
  { href: "/", label: "Chat", icon: MessagesSquare, match: (p) => p === "/" || p.startsWith("/c/") },
  { href: "/resources", label: "Resources", icon: Library, match: (p) => p.startsWith("/resources") },
  { href: "/search", label: "Search", icon: FileSearch, match: (p) => p.startsWith("/search") },
];

const ADMIN_NAV: NavItem[] = [
  { href: "/admin", label: "Admin dashboard", icon: Gauge, match: (p) => p === "/admin" },
  { href: "/admin/logs", label: "Retrieval logs", icon: Activity, match: (p) => p.startsWith("/admin/logs") },
  { href: "/admin/debug", label: "Retrieval debug", icon: Bug, match: (p) => p.startsWith("/admin/debug") },
  { href: "/settings", label: "Settings", icon: Settings, match: (p) => p.startsWith("/settings") },
];

function NavLinks({ items, onNavigate }: { items: NavItem[]; onNavigate?: () => void }) {
  const pathname = usePathname();
  return (
    <ul className="space-y-0.5">
      {items.map((item) => {
        const active = item.match(pathname);
        const Icon = item.icon;
        return (
          <li key={item.href}>
            <Link
              href={item.href}
              onClick={onNavigate}
              aria-current={active ? "page" : undefined}
              className={cn(
                "focus-ring flex items-center gap-2.5 rounded-md px-2 py-1.5 text-sm",
                active ? "bg-primary/10 font-medium text-primary" : "text-foreground/90 hover:bg-muted",
              )}
            >
              <Icon className="size-4 shrink-0" aria-hidden="true" />
              {item.label}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

export function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const isAdmin = useIsAdmin();
  const { startNewChat } = useChat();

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-2.5 px-4 pb-3 pt-4">
        <span className="flex size-8 items-center justify-center rounded-md bg-primary text-primary-foreground">
          <Scale className="size-4" aria-hidden="true" />
        </span>
        <div className="min-w-0">
          <p className="truncate font-serif text-sm font-semibold leading-tight">Regulatory Research</p>
          <p className="truncate text-[0.7rem] text-muted-foreground">BI · OJK · SIKePO · DJP</p>
        </div>
      </div>

      <div className="px-3">
        <Button
          variant="outline"
          className="w-full justify-between"
          onClick={() => {
            startNewChat();
            onNavigate?.();
          }}
          aria-keyshortcuts="Control+K Meta+K"
        >
          <span className="flex items-center gap-2">
            <MessageSquarePlus aria-hidden="true" />
            New chat
          </span>
          <kbd className="hidden rounded border bg-muted px-1.5 font-sans text-[0.65rem] text-muted-foreground sm:inline">
            Ctrl K
          </kbd>
        </Button>
      </div>

      <nav aria-label="Primary" className="space-y-3 px-2 pt-4">
        <NavLinks items={NAV} onNavigate={onNavigate} />
        {isAdmin ? (
          <div>
            <p className="px-2 pb-1 text-[0.7rem] font-semibold uppercase tracking-wide text-muted-foreground">Admin</p>
            <NavLinks items={ADMIN_NAV} onNavigate={onNavigate} />
          </div>
        ) : null}
      </nav>

      <div className="mt-4 min-h-0 flex-1 overflow-y-auto border-t pb-3 pt-3" aria-label="Conversation history" role="region">
        <ConversationList onNavigate={onNavigate} />
      </div>

      <div className="flex items-center gap-1 border-t px-2 py-2">
        <UserMenu />
        <ThemeToggle />
      </div>
    </div>
  );
}
