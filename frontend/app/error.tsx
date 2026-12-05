"use client";

import type { ErrorInfo } from "next/error";
import type { FC, ReactElement } from "react";

import { ErrorScreen } from "@/components/shell/error-screen";
import { type TRenderError, useErrorReport } from "@/hooks/use-error-report";

type TErrorPageProps = ErrorInfo & { error: TRenderError };

const ErrorPage: FC<TErrorPageProps> = (props): ReactElement => {
	useErrorReport(props.error);
	return (
		<ErrorScreen digest={props.error.digest} onRetry={props.unstable_retry} />
	);
};

export default ErrorPage;
