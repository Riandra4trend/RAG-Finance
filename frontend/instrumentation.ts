import type { Instrumentation } from "next";

import { LOG_EVENT } from "@/lib/log/log-event";
import { logger } from "@/lib/log/logger";

type TRequestHeaders = Parameters<Instrumentation.onRequestError>[1]["headers"];

const REQUEST_ID_HEADERS = ["x-request-id", "cf-ray"] as const;
const QUERY_SEPARATOR = "?";

const headerValue = (headers: TRequestHeaders, name: string): string | null => {
	const value = headers[name];
	return (Array.isArray(value) ? value[0] : value) ?? null;
};

const requestIdOf = (headers: TRequestHeaders): string | null =>
	REQUEST_ID_HEADERS.map((name): string | null =>
		headerValue(headers, name),
	).find((value): value is string => Boolean(value)) ?? null;

const digestOf = (error: unknown): string | null =>
	typeof error === "object" && error !== null && "digest" in error
		? String(error.digest)
		: null;

const pathWithoutQuery = (path: string): string =>
	path.split(QUERY_SEPARATOR, 1)[0] ?? path;

export const onRequestError: Instrumentation.onRequestError = (
	error,
	request,
	context,
): void => {
	logger.error(LOG_EVENT.SERVER_REQUEST_FAILED, {
		requestId: requestIdOf(request.headers),
		method: request.method,
		path: pathWithoutQuery(request.path),
		routePath: context.routePath,
		routeType: context.routeType,
		digest: digestOf(error),
		error,
	});
};
