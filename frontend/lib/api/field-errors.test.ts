import { describe, expect, it } from "vitest";

import { fieldErrorsOf, fieldErrorText } from "@/lib/api/field-errors";

describe("fieldErrorsOf", () => {
	it("reads the field list of a validation error envelope", (): void => {
		const details = {
			errors: [
				{ field: "email", message: "value is not a valid email address" },
				{ field: "", message: "Field required" },
				{ unexpected: true },
			],
		};
		expect(fieldErrorsOf(details)).toEqual([
			{ field: "email", message: "value is not a valid email address" },
			{ field: "", message: "Field required" },
		]);
	});

	it("returns nothing without details or with another shape", (): void => {
		expect(fieldErrorsOf(null)).toEqual([]);
		expect(fieldErrorsOf({ job_id: "abc" })).toEqual([]);
	});
});

describe("fieldErrorText", () => {
	it("prefixes the field when there is one", (): void => {
		expect(fieldErrorText({ field: "page_size", message: "too large" })).toBe(
			"page_size: too large",
		);
		expect(fieldErrorText({ field: "", message: "Field required" })).toBe(
			"Field required",
		);
	});
});
