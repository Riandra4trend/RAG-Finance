"use client";

import { AlertCircle, RotateCcw } from "lucide-react";
import Link from "next/link";
import type { FC, ReactElement } from "react";

import { Button, buttonVariants } from "@/components/ui/button";
import { ERROR_PAGE_MESSAGE } from "@/lib/messages/error-page";
import { ROUTE } from "@/lib/routes";

type TErrorScreenProps = {
	digest?: string;
	onRetry: () => void;
};

export const ErrorScreen: FC<TErrorScreenProps> = (props): ReactElement => (
	<main
		id="main-content"
		className="flex min-h-dvh flex-col items-center justify-center gap-3 px-4 text-center"
	>
		<AlertCircle className="size-8 text-destructive" aria-hidden="true" />
		<h1 className="font-serif text-2xl font-semibold">
			{ERROR_PAGE_MESSAGE.TITLE}
		</h1>
		<p role="alert" className="max-w-sm text-sm text-muted-foreground">
			{ERROR_PAGE_MESSAGE.BODY}
		</p>
		<p className="max-w-sm text-sm text-muted-foreground">
			{ERROR_PAGE_MESSAGE.NEXT_STEP}
		</p>
		{props.digest ? (
			<p className="text-xs text-muted-foreground">
				{ERROR_PAGE_MESSAGE.REFERENCE}{" "}
				<code className="select-all break-all font-mono">{props.digest}</code>
			</p>
		) : null}
		<div className="mt-2 flex flex-wrap justify-center gap-2">
			<Button onClick={props.onRetry}>
				<RotateCcw aria-hidden="true" />
				{ERROR_PAGE_MESSAGE.RETRY}
			</Button>
			<Link
				href={ROUTE.HOME}
				className={buttonVariants({ variant: "outline" })}
			>
				{ERROR_PAGE_MESSAGE.HOME}
			</Link>
		</div>
	</main>
);
