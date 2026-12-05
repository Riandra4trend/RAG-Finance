import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { FC, ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { getConfig, streamChat } from "@/lib/api/endpoints";
import { LOG_EVENT } from "@/lib/log/log-event";
import { API_ERROR_MESSAGE } from "@/lib/messages/api-error";
import { CHAT_MESSAGE } from "@/lib/messages/chat";
import { ChatProvider, useChat } from "@/providers/chat-provider";
import { setMockLocation } from "@/test/navigation";
import { renderWithProviders } from "@/test/render";
import type { AppConfig, ChatStreamEvent } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
	...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
	getConfig: vi.fn(),
	streamChat: vi.fn(),
}));

const REQUEST_ID = "req-stream";
const SEND = "Send";
const NO_ERROR = "none";

const CONFIG: AppConfig = {
	app_name: "RAG Finance",
	version: "1.1.0",
	environment: "test",
	auth_enabled: false,
	domains: [],
	models: [],
	model_options: [],
	default_model: null,
	llm_configured: true,
	general_knowledge_fallback: false,
	embedding_model: "gemini-embedding-2",
	reranker: "none",
	ocr_available: false,
	max_upload_mb: 50,
	allowed_upload_extensions: [".pdf"],
};

const ErrorProbe: FC = (): ReactElement => {
	const chat = useChat();
	return (
		<>
			<button
				type="button"
				onClick={(): void => chat.send("Tarif PPh 21?", null)}
			>
				{SEND}
			</button>
			<output data-testid="error">
				{chat.turn?.error ? JSON.stringify(chat.turn.error) : NO_ERROR}
			</output>
		</>
	);
};

const sendAndReadError = async (): Promise<Record<string, unknown>> => {
	renderWithProviders(
		<ChatProvider>
			<ErrorProbe />
		</ChatProvider>,
	);
	await userEvent.click(await screen.findByRole("button", { name: SEND }));
	const output = screen.getByTestId("error");
	await waitFor((): void => {
		expect(output).not.toHaveTextContent(NO_ERROR);
	});
	return JSON.parse(output.textContent ?? "{}") as Record<string, unknown>;
};

beforeEach((): void => {
	setMockLocation("/c/conv-1");
	vi.mocked(getConfig).mockResolvedValue(CONFIG);
});

describe("ChatProvider errors", () => {
	it("gives a stream error the stream's request id when the event carries none", async (): Promise<void> => {
		vi.mocked(streamChat).mockImplementation(
			async function* (_body, _signal, onOpen) {
				onOpen?.(REQUEST_ID);
				yield {
					event: "error",
					data: {
						code: "internal_error",
						message: "Something went wrong on our side.",
					},
				} as ChatStreamEvent;
			},
		);

		expect(await sendAndReadError()).toMatchObject({ request_id: REQUEST_ID });
	});

	it("reports a stream that drops mid-answer as interrupted and logs the cause", async (): Promise<void> => {
		const log = vi.spyOn(console, "error").mockImplementation((): void => {});
		vi.mocked(streamChat).mockImplementation(
			async function* (_body, _signal, onOpen) {
				onOpen?.(REQUEST_ID);
				yield { event: "token", data: { text: "Tarif" } } as ChatStreamEvent;
				throw new TypeError("network error");
			},
		);

		expect(await sendAndReadError()).toMatchObject({
			message: CHAT_MESSAGE.STREAM_ENDED,
			request_id: REQUEST_ID,
		});
		expect(log).toHaveBeenCalledWith(
			LOG_EVENT.CHAT_STREAM_FAILED,
			expect.objectContaining({ requestId: REQUEST_ID }),
		);
	});

	it("says the browser is offline when the stream drops while offline", async (): Promise<void> => {
		vi.spyOn(console, "error").mockImplementation((): void => {});
		vi.mocked(streamChat).mockImplementation(
			async function* (_body, _signal, onOpen) {
				onOpen?.(REQUEST_ID);
				vi.spyOn(window.navigator, "onLine", "get").mockReturnValue(false);
				yield { event: "token", data: { text: "Tarif" } } as ChatStreamEvent;
				throw new TypeError("network error");
			},
		);

		expect(await sendAndReadError()).toMatchObject({
			message: API_ERROR_MESSAGE.OFFLINE,
		});
	});
});
