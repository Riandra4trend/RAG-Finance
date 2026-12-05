export const LOG_EVENT = {
	RENDER_FAILED: "render_failed",
	SERVER_REQUEST_FAILED: "server_request_failed",
	QUERY_FAILED: "query_failed",
	CHAT_STREAM_FAILED: "chat_stream_failed",
	CHAT_STREAM_INTERRUPTED: "chat_stream_interrupted",
	CHAT_STREAM_EVENT_UNREADABLE: "chat_stream_event_unreadable",
	ROOT_VERSION_UNREADABLE: "root_version_unreadable",
} as const;

export type TLogEvent = (typeof LOG_EVENT)[keyof typeof LOG_EVENT];
