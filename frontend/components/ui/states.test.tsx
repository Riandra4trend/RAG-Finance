import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ErrorState } from "@/components/ui/states";
import { ApiError, networkError } from "@/lib/api/client";
import { API_ERROR_MESSAGE } from "@/lib/messages/api-error";
import { STATES_MESSAGE } from "@/lib/messages/states";

const REQUEST_ID = "req-500";

const apiError = (
	status: number,
	details: Record<string, unknown> | null = null,
): ApiError =>
	new ApiError({
		code: "failure",
		message: "The request failed.",
		status,
		requestId: REQUEST_ID,
		details,
	});

afterEach((): void => {
	vi.unstubAllGlobals();
});

describe("ErrorState", () => {
	it("shows the reference of a server error so it can be quoted", (): void => {
		render(<ErrorState error={apiError(500)} />);
		expect(screen.getByRole("alert")).toHaveTextContent(
			`${STATES_MESSAGE.REFERENCE} ${REQUEST_ID}`,
		);
	});

	it("hides the reference of a client error", (): void => {
		render(<ErrorState error={apiError(409)} />);
		expect(screen.queryByText(REQUEST_ID)).not.toBeInTheDocument();
	});

	it("lists the fields of a validation error", (): void => {
		const details = {
			errors: [
				{ field: "email", message: "value is not a valid email address" },
			],
		};
		render(<ErrorState error={apiError(422, details)} />);
		expect(
			screen.getByRole("list", { name: STATES_MESSAGE.FIELD_ERRORS }),
		).toHaveTextContent("email: value is not a valid email address");
	});

	it("tells an offline user to reconnect", (): void => {
		vi.stubGlobal("navigator", { onLine: false });
		render(<ErrorState error={networkError()} />);
		expect(screen.getByRole("alert")).toHaveTextContent(
			API_ERROR_MESSAGE.OFFLINE,
		);
		expect(screen.getByRole("alert")).toHaveTextContent(
			API_ERROR_MESSAGE.OFFLINE_ACTION,
		);
	});

	it("never shows the text of an unexpected exception", (): void => {
		render(
			<ErrorState error={new Error("connection refused to 10.0.0.5:5432")} />,
		);
		expect(screen.getByRole("alert")).toHaveTextContent(
			API_ERROR_MESSAGE.UNEXPECTED,
		);
		expect(screen.queryByText(/10\.0\.0\.5/)).not.toBeInTheDocument();
	});
});
