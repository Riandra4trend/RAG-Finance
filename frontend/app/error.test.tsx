import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import ErrorPage from "@/app/error";
import { LOG_EVENT } from "@/lib/log/log-event";
import { ERROR_PAGE_MESSAGE } from "@/lib/messages/error-page";

const DIGEST = "1234567890";
const SECRET_DETAIL = "relation users does not exist";

const renderError = (): { retry: ReturnType<typeof vi.fn> } => {
	const retry = vi.fn();
	const error = Object.assign(new Error(SECRET_DETAIL), { digest: DIGEST });
	render(<ErrorPage error={error} reset={vi.fn()} unstable_retry={retry} />);
	return { retry };
};

describe("app error boundary", () => {
	it("shows a fixed message with the digest as the reference", (): void => {
		vi.spyOn(console, "error").mockImplementation((): void => {});
		renderError();
		expect(
			screen.getByRole("heading", { name: ERROR_PAGE_MESSAGE.TITLE }),
		).toBeInTheDocument();
		expect(screen.getByText(DIGEST)).toBeInTheDocument();
		expect(
			screen.queryByText(new RegExp(SECRET_DETAIL)),
		).not.toBeInTheDocument();
	});

	it("logs the failure once and retries on request", async (): Promise<void> => {
		const log = vi.spyOn(console, "error").mockImplementation((): void => {});
		const { retry } = renderError();
		expect(log).toHaveBeenCalledWith(
			LOG_EVENT.RENDER_FAILED,
			expect.objectContaining({ digest: DIGEST }),
		);
		await userEvent.click(
			screen.getByRole("button", { name: ERROR_PAGE_MESSAGE.RETRY }),
		);
		expect(retry).toHaveBeenCalledTimes(1);
	});
});
