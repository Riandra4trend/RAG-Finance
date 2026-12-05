import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AssistantMessage } from "@/components/chat/assistant-message";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { AssistantItem } from "@/lib/chat-thread";
import { CHAT_MESSAGE } from "@/lib/messages/chat";
import { STATES_MESSAGE } from "@/lib/messages/states";

const REQUEST_ID = "req-stream";

const failedAnswer = (): AssistantItem => ({
	kind: "assistant",
	key: "a1",
	messageId: null,
	content: "",
	citations: [],
	nearMisses: [],
	isSufficient: null,
	answerMode: null,
	warnings: [],
	unverifiedReferences: [],
	status: "error",
	error: {
		message: CHAT_MESSAGE.STREAM_ENDED,
		suggestedAction: CHAT_MESSAGE.STREAM_ENDED_ACTION,
		requestId: REQUEST_ID,
	},
	domain: "tax",
	model: null,
	feedbackRating: null,
	feedbackComment: null,
	live: null,
	isLast: true,
});

describe("AssistantMessage errors", () => {
	it("shows the reference of a failed answer next to the message", (): void => {
		render(
			<AssistantMessage
				item={failedAnswer()}
				domainLabel={null}
				selected={false}
				canRegenerate={false}
				onSelectCitation={vi.fn()}
				onShowSources={vi.fn()}
				onRegenerate={vi.fn()}
				onRetry={vi.fn()}
			/>,
			{ wrapper: TooltipProvider },
		);
		const alert = screen.getByRole("alert");
		expect(alert).toHaveTextContent(CHAT_MESSAGE.STREAM_ENDED);
		expect(alert).toHaveTextContent(
			`${STATES_MESSAGE.REFERENCE} ${REQUEST_ID}`,
		);
	});
});
