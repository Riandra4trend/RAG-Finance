import { API_ERROR_MESSAGE } from "@/lib/messages/api-error";

export const HTTP_STATUS = {
	NO_CONTENT: 204,
	BAD_REQUEST: 400,
	UNAUTHORIZED: 401,
	FORBIDDEN: 403,
	NOT_FOUND: 404,
	CONFLICT: 409,
	PAYLOAD_TOO_LARGE: 413,
	UNPROCESSABLE_CONTENT: 422,
	TOO_MANY_REQUESTS: 429,
	INTERNAL_SERVER_ERROR: 500,
	BAD_GATEWAY: 502,
	SERVICE_UNAVAILABLE: 503,
	GATEWAY_TIMEOUT: 504,
	EDGE_ORIGIN_TIMEOUT: 524,
} as const;

export const API_HEADER = {
	REQUEST_ID: "X-Request-ID",
} as const;

export const CLIENT_ERROR_CODE = {
	OFFLINE: "offline",
	UNREACHABLE: "network_error",
	UNEXPECTED: "unexpected_error",
	INVALID_RESPONSE: "invalid_response",
	STREAM_UNAVAILABLE: "stream_unavailable",
	STREAM_INTERRUPTED: "stream_interrupted",
} as const;

export const HTTP_ERROR_CODE_PREFIX = "http_";

const EDGE_ERROR_RANGE = { FIRST: 520, LAST: 530 } as const;

const STATUS_MESSAGE: Readonly<Partial<Record<number, string>>> = {
	[HTTP_STATUS.BAD_REQUEST]: API_ERROR_MESSAGE.BAD_REQUEST,
	[HTTP_STATUS.UNAUTHORIZED]: API_ERROR_MESSAGE.SESSION_EXPIRED,
	[HTTP_STATUS.FORBIDDEN]: API_ERROR_MESSAGE.FORBIDDEN,
	[HTTP_STATUS.NOT_FOUND]: API_ERROR_MESSAGE.NOT_FOUND,
	[HTTP_STATUS.CONFLICT]: API_ERROR_MESSAGE.CONFLICT,
	[HTTP_STATUS.PAYLOAD_TOO_LARGE]: API_ERROR_MESSAGE.PAYLOAD_TOO_LARGE,
	[HTTP_STATUS.UNPROCESSABLE_CONTENT]: API_ERROR_MESSAGE.INVALID_FIELDS,
	[HTTP_STATUS.TOO_MANY_REQUESTS]: API_ERROR_MESSAGE.TOO_MANY_REQUESTS,
	[HTTP_STATUS.GATEWAY_TIMEOUT]: API_ERROR_MESSAGE.TIMEOUT,
	[HTTP_STATUS.EDGE_ORIGIN_TIMEOUT]: API_ERROR_MESSAGE.TIMEOUT,
};

export const isServerErrorStatus = (status: number): boolean =>
	status >= HTTP_STATUS.INTERNAL_SERVER_ERROR;

export const isServiceUnavailableStatus = (status: number): boolean =>
	status === HTTP_STATUS.BAD_GATEWAY ||
	status === HTTP_STATUS.SERVICE_UNAVAILABLE ||
	(status >= EDGE_ERROR_RANGE.FIRST &&
		status <= EDGE_ERROR_RANGE.LAST &&
		status !== HTTP_STATUS.EDGE_ORIGIN_TIMEOUT);

export const fallbackMessage = (status: number): string => {
	const known = STATUS_MESSAGE[status];
	if (known) return known;
	if (isServiceUnavailableStatus(status))
		return API_ERROR_MESSAGE.SERVICE_UNAVAILABLE;
	return isServerErrorStatus(status)
		? API_ERROR_MESSAGE.SERVER_ERROR
		: API_ERROR_MESSAGE.REQUEST_FAILED;
};

export const fallbackAction = (status: number): string | null =>
	isServiceUnavailableStatus(status)
		? API_ERROR_MESSAGE.SERVICE_UNAVAILABLE_ACTION
		: null;

export const isBrowserOffline = (): boolean =>
	typeof navigator !== "undefined" && navigator.onLine === false;
