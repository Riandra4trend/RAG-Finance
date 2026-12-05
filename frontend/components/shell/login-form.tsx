"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Scale } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { queryKeys, useConfig } from "@/hooks/use-api";
import { login } from "@/lib/api/endpoints";
import { safeNextPath } from "@/lib/auth";
import { LOGIN_MESSAGE } from "@/lib/messages/login";

export function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const next = safeNextPath(searchParams.get("next"));
  const config = useConfig();
  const queryClient = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  const mutation = useMutation({
    mutationFn: () => login({ email: email.trim(), password }),
    onSuccess: (user) => {
      queryClient.setQueryData(queryKeys.me, user);
      router.replace(next);
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (email.trim() && password) mutation.mutate();
  };

  return (
    <Card className="w-full max-w-sm">
      <CardContent className="space-y-6 py-6">
        <div className="flex items-center gap-2.5">
          <span className="flex size-9 items-center justify-center rounded-md bg-primary text-primary-foreground">
            <Scale className="size-4" aria-hidden="true" />
          </span>
          <div>
            <h1 className="font-serif text-lg font-semibold leading-tight">Regulatory Research</h1>
            <p className="text-xs text-muted-foreground">Sign in to continue</p>
          </div>
        </div>

        {config.isLoading ? (
          <div className="space-y-3" aria-label="Loading">
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
          </div>
        ) : config.isError ? (
          <ErrorState error={config.error} onRetry={() => void config.refetch()} title={LOGIN_MESSAGE.CONFIG_FAILED} />
        ) : config.data && !config.data.auth_enabled ? (
          <div className="space-y-3 text-sm">
            <p className="text-muted-foreground">
              Authentication is disabled on this server (local development). No sign-in is needed.
            </p>
            <Link href={next} className={buttonVariants({ className: "w-full" })}>
              Continue
            </Link>
          </div>
        ) : (
          <form onSubmit={submit} className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="login-email">Email</Label>
              <Input
                id="login-email"
                type="email"
                autoComplete="username"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                required
                autoFocus
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="login-password">Password</Label>
              <Input
                id="login-password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                required
              />
            </div>
            {mutation.isError ? <ErrorState error={mutation.error} compact /> : null}
            <Button type="submit" className="w-full" disabled={mutation.isPending}>
              {mutation.isPending ? "Signing in…" : "Sign in"}
            </Button>
          </form>
        )}
      </CardContent>
    </Card>
  );
}
