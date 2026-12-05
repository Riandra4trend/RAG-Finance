export const CHAT_MESSAGE = {
	ANSWER_FAILED: "The answer could not be generated.",
	STREAM_ENDED: "The answer stream ended before the answer was complete.",
	STREAM_ENDED_ACTION: "Retry the question.",
	STREAM_UNAVAILABLE: "This browser could not open the answer stream.",
} as const;
