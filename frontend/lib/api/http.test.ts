import { afterEach, describe, expect, it, vi } from "vitest";

import {
	fallbackAction,
	fallbackMessage,
	HTTP_STATUS,
	isBrowserOffline,
	isServiceUnavailableStatus,
} from "@/lib/api/http";
import { API_ERROR_MESSAGE } from "@/lib/messages/api-error";

const EDGE_ORIGIN_UNREACHABLE = 523;
const TUNNEL_ERROR = 530;
const NOT_IMPLEMENTED = 501;
const TEAPOT = 418;

afterEach((): void => {
	vi.unstubAllGlobals();
});

describe("fallbackMessage", () => {
	it("names a gateway or edge failure as the service being unavailable", (): void => {
		expect(fallbackMessage(HTTP_STATUS.BAD_GATEWAY)).toBe(
			API_ERROR_MESSAGE.SERVICE_UNAVAILABLE,
		);
		expect(fallbackMessage(HTTP_STATUS.SERVICE_UNAVAILABLE)).toBe(
			API_ERROR_MESSAGE.SERVICE_UNAVAILABLE,
		);
		expect(fallbackMessage(EDGE_ORIGIN_UNREACHABLE)).toBe(
			API_ERROR_MESSAGE.SERVICE_UNAVAILABLE,
		);
		expect(fallbackMessage(TUNNEL_ERROR)).toBe(
			API_ERROR_MESSAGE.SERVICE_UNAVAILABLE,
		);
	});

	it("names a timeout as a timeout", (): void => {
		expect(fallbackMessage(HTTP_STATUS.GATEWAY_TIMEOUT)).toBe(
			API_ERROR_MESSAGE.TIMEOUT,
		);
		expect(fallbackMessage(HTTP_STATUS.EDGE_ORIGIN_TIMEOUT)).toBe(
			API_ERROR_MESSAGE.TIMEOUT,
		);
	});

	it("falls back by status class", (): void => {
		expect(fallbackMessage(NOT_IMPLEMENTED)).toBe(
			API_ERROR_MESSAGE.SERVER_ERROR,
		);
		expect(fallbackMessage(TEAPOT)).toBe(API_ERROR_MESSAGE.REQUEST_FAILED);
		expect(fallbackMessage(HTTP_STATUS.UNPROCESSABLE_CONTENT)).toBe(
			API_ERROR_MESSAGE.INVALID_FIELDS,
		);
	});
});

describe("fallbackAction", () => {
	it("suggests waiting only when the service is unavailable", (): void => {
		expect(fallbackAction(HTTP_STATUS.SERVICE_UNAVAILABLE)).toBe(
			API_ERROR_MESSAGE.SERVICE_UNAVAILABLE_ACTION,
		);
		expect(fallbackAction(HTTP_STATUS.NOT_FOUND)).toBeNull();
		expect(isServiceUnavailableStatus(HTTP_STATUS.EDGE_ORIGIN_TIMEOUT)).toBe(
			false,
		);
	});
});

describe("isBrowserOffline", () => {
	it("follows navigator.onLine", (): void => {
		vi.stubGlobal("navigator", { onLine: false });
		expect(isBrowserOffline()).toBe(true);
		vi.stubGlobal("navigator", { onLine: true });
		expect(isBrowserOffline()).toBe(false);
	});
});
