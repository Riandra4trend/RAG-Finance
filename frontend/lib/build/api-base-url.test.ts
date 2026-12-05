import { describe, expect, it } from "vitest";

import {
	API_BASE_URL_PROBLEM,
	apiBaseUrlProblem,
	assertApiBaseUrl,
	EBuildConfig,
	isContinuousIntegration,
} from "@/lib/build/api-base-url";

const PRODUCTION_URL = "https://rag-api.weaveward.com";
const LOCAL_URL = "http://localhost:8000";

describe("apiBaseUrlProblem", () => {
	it("accepts an https origin", (): void => {
		expect(apiBaseUrlProblem(PRODUCTION_URL, false)).toBeNull();
	});

	it("rejects a missing, blank or malformed value", (): void => {
		expect(apiBaseUrlProblem(undefined, true)).toBe(
			API_BASE_URL_PROBLEM.MISSING,
		);
		expect(apiBaseUrlProblem("  ", true)).toBe(API_BASE_URL_PROBLEM.MISSING);
		expect(apiBaseUrlProblem("rag-api.weaveward.com", true)).toBe(
			API_BASE_URL_PROBLEM.INVALID,
		);
	});

	it("rejects plain http, allowing localhost only for a local run", (): void => {
		expect(apiBaseUrlProblem("http://rag-api.weaveward.com", true)).toBe(
			API_BASE_URL_PROBLEM.NOT_HTTPS,
		);
		expect(apiBaseUrlProblem(LOCAL_URL, true)).toBeNull();
		expect(apiBaseUrlProblem("http://127.0.0.1:8000", true)).toBeNull();
		expect(apiBaseUrlProblem(LOCAL_URL, false)).toBe(
			API_BASE_URL_PROBLEM.NOT_HTTPS,
		);
	});
});

describe("isContinuousIntegration", () => {
	it("reads the CI flags, treating false values as unset", (): void => {
		expect(isContinuousIntegration({ CI: "true" })).toBe(true);
		expect(isContinuousIntegration({ WORKERS_CI: "1" })).toBe(true);
		expect(isContinuousIntegration({ CI: "false" })).toBe(false);
		expect(isContinuousIntegration({})).toBe(false);
	});
});

describe("assertApiBaseUrl", () => {
	it("fails the build with a message that says what to set", (): void => {
		expect((): void => assertApiBaseUrl({})).toThrow(EBuildConfig);
		expect((): void => assertApiBaseUrl({})).toThrow(
			API_BASE_URL_PROBLEM.MISSING,
		);
		expect((): void =>
			assertApiBaseUrl({ NEXT_PUBLIC_API_BASE_URL: LOCAL_URL, CI: "true" }),
		).toThrow(API_BASE_URL_PROBLEM.NOT_HTTPS);
	});

	it("passes for the production origin and a local run", (): void => {
		expect((): void =>
			assertApiBaseUrl({
				NEXT_PUBLIC_API_BASE_URL: PRODUCTION_URL,
				CI: "true",
			}),
		).not.toThrow();
		expect((): void =>
			assertApiBaseUrl({ NEXT_PUBLIC_API_BASE_URL: LOCAL_URL }),
		).not.toThrow();
	});
});
