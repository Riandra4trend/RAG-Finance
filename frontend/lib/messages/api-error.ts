export const API_ERROR_MESSAGE = {
	OFFLINE: "You are offline.",
	OFFLINE_ACTION: "Reconnect to the internet, then try again.",
	UNREACHABLE: "Cannot reach the server.",
	UNREACHABLE_ACTION:
		"Check your connection and try again in a moment. If it keeps failing, the service may be down: tell an administrator.",
	SERVICE_UNAVAILABLE: "The service is temporarily unavailable.",
	SERVICE_UNAVAILABLE_ACTION: "Try again in a few minutes.",
	TIMEOUT: "The server took too long to respond.",
	BAD_REQUEST: "The request was not accepted by the server.",
	SESSION_EXPIRED: "Your session has expired. Please sign in again.",
	FORBIDDEN: "Administrator access required.",
	NOT_FOUND: "The requested item was not found.",
	CONFLICT:
		"This action conflicts with the current state. Refresh and try again.",
	PAYLOAD_TOO_LARGE: "The file is larger than the server accepts.",
	INVALID_FIELDS: "Some of the submitted values are invalid.",
	TOO_MANY_REQUESTS: "Too many requests. Wait a moment and try again.",
	SERVER_ERROR:
		"The server could not complete the request. Try again in a moment.",
	REQUEST_FAILED: "The request could not be completed.",
	UNEXPECTED: "Something went wrong. Try again.",
	INVALID_RESPONSE: "The server returned a response that could not be read.",
} as const;
