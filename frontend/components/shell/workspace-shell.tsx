"use client";

import { Menu, Scale } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

import { SidebarContent } from "@/components/shell/sidebar";
import { Button } from "@/components/ui/button";
import { Dialog, SheetContent } from "@/components/ui/dialog";
import { ChatProvider, useChat } from "@/providers/chat-provider";

function Shortcuts() {
  const { startNewChat } = useChat();
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === "k") {
        event.preventDefault();
        startNewChat();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [startNewChat]);
  return null;
}

export function WorkspaceShell({ children }: { children: ReactNode }) {
  const [drawerOpen, setDrawerOpen] = useState(false);

  return (
    <ChatProvider>
      <Shortcuts />
      <div className="flex h-dvh overflow-hidden">
        <aside className="hidden w-64 shrink-0 border-r bg-muted/30 lg:block" aria-label="Sidebar">
          <SidebarContent />
        </aside>

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex items-center gap-2 border-b px-2 py-2 lg:hidden">
            <Dialog open={drawerOpen} onOpenChange={setDrawerOpen}>
              <Button
                variant="ghost"
                size="icon"
                aria-label="Open navigation"
                aria-expanded={drawerOpen}
                aria-controls="mobile-navigation"
                onClick={() => setDrawerOpen(true)}
              >
                <Menu aria-hidden="true" />
              </Button>
              <SheetContent id="mobile-navigation" side="left" title="Navigation" className="w-[min(18rem,calc(100vw-3rem))]">
                <SidebarContent onNavigate={() => setDrawerOpen(false)} />
              </SheetContent>
            </Dialog>
            <Scale className="size-4 text-primary" aria-hidden="true" />
            <span className="truncate font-serif text-sm font-semibold">Regulatory Research</span>
          </header>

          <main id="main-content" className="min-h-0 flex-1 overflow-hidden">
            {children}
          </main>
        </div>
      </div>
    </ChatProvider>
  );
}
