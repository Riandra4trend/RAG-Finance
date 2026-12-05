import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api/client";
import { REDACTED, redactFields, redactText } from "@/lib/log/redact";

const REQUEST_ID = "550e8400-e29b-41d4-a716-446655440000";

describe("redactText", () => {
	it("masks credentials inside URLs and keeps the host readable", (): void => {
		expect(
			redactText("postgresql://ragfinance:s3cret@db:5432/ragfinance"),
		).toBe("postgresql://***:***@db:5432/ragfinance");
	});

	it("masks emails, phone numbers and bearer tokens", (): void => {
		expect(redactText("login failed for admin@example.co.id")).toBe(
			"login failed for [email]",
		);
		expect(redactText("call +62 812-3456-7890 or 081234567890")).toBe(
			"call [phone] or [phone]",
		);
		expect(redactText("Authorization: Bearer abc.def-123")).toBe(
			`Authorization: Bearer ${REDACTED}`,
		);
	});

	it("keeps request ids, dates and plain numbers", (): void => {
		const text = `request ${REQUEST_ID} at 2026-10-12 took 1500 ms`;
		expect(redactText(text)).toBe(text);
	});
});

describe("redactFields", () => {
	it("censors secret-looking keys at any depth", (): void => {
		expect(
			redactFields({
				password: "hunter2",
				headers: {
					authorization: "Bearer x",
					cookie: "session=1",
					accept: "*/*",
				},
				nested: { apiKey: "sk-1", api_key: "sk-2", token: "t" },
			}),
		).toEqual({
			password: REDACTED,
			headers: { authorization: REDACTED, cookie: REDACTED, accept: "*/*" },
			nested: { apiKey: REDACTED, api_key: REDACTED, token: REDACTED },
		});
	});

	it("turns errors into their name, redacted message and fields", (): void => {
		const error = new ApiError({
			code: "internal_error",
			message: "Failed for admin@example.com",
			status: 500,
			requestId: REQUEST_ID,
		});
		expect(redactFields({ error })).toEqual({
			error: expect.objectContaining({
				name: "ApiError",
				message: "Failed for [email]",
				code: "internal_error",
				status: 500,
				requestId: REQUEST_ID,
			}),
		});
	});

	it("stops at a fixed depth so cycles cannot loop", (): void => {
		const cycle: Record<string, unknown> = { name: "cycle" };
		cycle.self = cycle;
		expect(JSON.stringify(redactFields({ cycle }))).toContain(REDACTED);
	});
});
