import { afterEach, describe, expect, it, vi } from "vitest";

import { API_HEADER, CLIENT_ERROR_CODE } from "@/lib/api/http";
import { streamChat } from "@/lib/api/stream-chat";
import { LOG_EVENT } from "@/lib/log/log-event";
import type { ChatStreamEvent } from "@/types/api";

const REQUEST_ID = "req-stream";
const SSE_BODY = [
	"event: token",
	"data: {not json",
	"",
	"event: token",
	"data: {also not json",
	"",
	"event: token",
	'data: {"text":"Halo"}',
	"",
	"",
].join("\n");

const streamResponse = (body: string | null): Response =>
	new Response(body, {
		status: 200,
		headers: { [API_HEADER.REQUEST_ID]: REQUEST_ID },
	});

const collect = async (
	events: AsyncGenerator<ChatStreamEvent>,
): Promise<ChatStreamEvent[]> => {
	const collected: ChatStreamEvent[] = [];
	for await (const event of events) collected.push(event);
	return collected;
};

afterEach((): void => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe("streamChat", () => {
	it("reports the stream's request id and skips unreadable events with one log line", async (): Promise<void> => {
		vi.stubGlobal("fetch", vi.fn().mockResolvedValue(streamResponse(SSE_BODY)));
		const warn = vi.spyOn(console, "warn").mockImplementation((): void => {});
		const onOpen = vi.fn();

		const events = await collect(
			streamChat(
				{ message: "Apa itu PPh 21?" },
				new AbortController().signal,
				onOpen,
			),
		);

		expect(onOpen).toHaveBeenCalledWith(REQUEST_ID);
		expect(events).toEqual([{ event: "token", data: { text: "Halo" } }]);
		expect(warn).toHaveBeenCalledTimes(1);
		expect(warn.mock.calls[0][0]).toBe(LOG_EVENT.CHAT_STREAM_EVENT_UNREADABLE);
		expect(warn.mock.calls[0][1]).toMatchObject({ requestId: REQUEST_ID });
	});

	it("fails with the request id when the browser cannot read the stream", async (): Promise<void> => {
		vi.stubGlobal("fetch", vi.fn().mockResolvedValue(streamResponse(null)));

		await expect(
			collect(streamChat({ message: "Halo" }, new AbortController().signal)),
		).rejects.toMatchObject({
			code: CLIENT_ERROR_CODE.STREAM_UNAVAILABLE,
			requestId: REQUEST_ID,
		});
	});
});
