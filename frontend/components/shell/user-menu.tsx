"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { LogOut, UserRound } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { useConfig, useMe } from "@/hooks/use-api";
import { toApiError } from "@/lib/api/client";
import { logout } from "@/lib/api/endpoints";

export function UserMenu() {
  const me = useMe();
  const config = useConfig();
  const queryClient = useQueryClient();
  const signOut = useMutation({
    mutationFn: logout,
    onSuccess: () => {
      queryClient.clear();
      window.location.assign("/login");
    },
    onError: (error) => toast.error(toApiError(error).message),
  });

  if (me.isLoading) return <Skeleton className="h-9 flex-1" />;
  if (!me.data) {
    return <p className="flex-1 truncate px-2 text-xs text-muted-foreground">Not signed in</p>;
  }

  const name = me.data.name || me.data.email;
  const authEnabled = config.data?.auth_enabled ?? true;

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" className="h-10 min-w-0 flex-1 justify-start gap-2 px-2" aria-label={`Account: ${name}`}>
          <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-primary/10 text-primary">
            <UserRound className="size-4" aria-hidden="true" />
          </span>
          <span className="min-w-0 text-left">
            <span className="block truncate text-sm">{name}</span>
            <span className="block truncate text-xs capitalize text-muted-foreground">{me.data.role}</span>
          </span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" side="top" className="w-56">
        <DropdownMenuLabel className="truncate">{me.data.email}</DropdownMenuLabel>
        {authEnabled ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => signOut.mutate()} disabled={signOut.isPending}>
              <LogOut aria-hidden="true" /> Sign out
            </DropdownMenuItem>
          </>
        ) : (
          <DropdownMenuLabel className="text-xs">Local development: authentication is disabled.</DropdownMenuLabel>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
