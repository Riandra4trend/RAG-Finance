import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api/client";
import { errorDescription } from "@/lib/api/error-toast";
import { STATES_MESSAGE } from "@/lib/messages/states";

const apiError = (status: number, suggestedAction: string | null): ApiError =>
	new ApiError({
		code: "failure",
		message: "The request failed.",
		status,
		suggestedAction,
		requestId: "req-9",
	});

describe("errorDescription", () => {
	it("adds the reference of a server error after the suggested action", (): void => {
		expect(errorDescription(apiError(500, "Try again."))).toBe(
			`Try again. ${STATES_MESSAGE.REFERENCE} req-9`,
		);
	});

	it("keeps client errors to the suggested action", (): void => {
		expect(errorDescription(apiError(409, "Refresh the page."))).toBe(
			"Refresh the page.",
		);
		expect(errorDescription(apiError(404, null))).toBeUndefined();
	});
});
