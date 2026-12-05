"use client";

import "./globals.css";

import type { ErrorInfo } from "next/error";
import type { FC, ReactElement } from "react";

import { ErrorScreen } from "@/components/shell/error-screen";
import { type TRenderError, useErrorReport } from "@/hooks/use-error-report";
import { ERROR_PAGE_MESSAGE } from "@/lib/messages/error-page";

type TGlobalErrorPageProps = ErrorInfo & { error: TRenderError };

const DOCUMENT_LANGUAGE = "en";

const GlobalErrorPage: FC<TGlobalErrorPageProps> = (props): ReactElement => {
	useErrorReport(props.error);
	return (
		<html lang={DOCUMENT_LANGUAGE}>
			<body className="min-h-dvh font-sans">
				<title>{ERROR_PAGE_MESSAGE.TITLE}</title>
				<ErrorScreen
					digest={props.error.digest}
					onRetry={props.unstable_retry}
				/>
			</body>
		</html>
	);
};

export default GlobalErrorPage;
