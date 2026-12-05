import { ApiError, apiFetch } from "@/lib/api/client";
import { API_HEADER, CLIENT_ERROR_CODE } from "@/lib/api/http";
import { readSse } from "@/lib/api/sse";
import { LOG_EVENT } from "@/lib/log/log-event";
import { logger } from "@/lib/log/logger";
import { CHAT_MESSAGE } from "@/lib/messages/chat";
import type { ChatRequest, ChatStreamEvent } from "@/types/api";

const STREAM_PATH = "/chat/stream";
const STREAM_METHOD = "POST";
const STREAM_ACCEPT = { Accept: "text/event-stream" } as const;

const STREAM_EVENTS: ReadonlySet<string> = new Set<ChatStreamEvent["event"]>([
	"conversation",
	"status",
	"domain",
	"analysis",
	"sources",
	"answer_mode",
	"token",
	"done",
	"error",
]);

export type TStreamOpenHandler = (requestId: string | null) => void;

type TParsedData = { ok: true; data: unknown } | { ok: false; error: unknown };

const parseData = (raw: string): TParsedData => {
	try {
		return { ok: true, data: JSON.parse(raw) };
	} catch (error) {
		return { ok: false, error };
	}
};

export async function* streamChat(
	body: ChatRequest,
	signal: AbortSignal,
	onOpen?: TStreamOpenHandler,
): AsyncGenerator<ChatStreamEvent> {
	const response = await apiFetch(STREAM_PATH, {
		method: STREAM_METHOD,
		json: body,
		signal,
		headers: STREAM_ACCEPT,
	});
	const requestId = response.headers.get(API_HEADER.REQUEST_ID);
	onOpen?.(requestId);
	if (!response.body) {
		throw new ApiError({
			code: CLIENT_ERROR_CODE.STREAM_UNAVAILABLE,
			message: CHAT_MESSAGE.STREAM_UNAVAILABLE,
			status: response.status,
			requestId,
		});
	}
	let unreadableReported = false;
	for await (const message of readSse(response.body)) {
		if (!STREAM_EVENTS.has(message.event)) continue;
		const parsed = parseData(message.data);
		if (parsed.ok) {
			yield { event: message.event, data: parsed.data } as ChatStreamEvent;
			continue;
		}
		if (!unreadableReported) {
			logger.warn(LOG_EVENT.CHAT_STREAM_EVENT_UNREADABLE, {
				event: message.event,
				requestId,
				error: parsed.error,
			});
		}
		unreadableReported = true;
	}
}
