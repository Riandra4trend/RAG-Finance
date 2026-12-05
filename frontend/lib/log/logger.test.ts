import { afterEach, describe, expect, it, vi } from "vitest";

import { LOG_EVENT } from "@/lib/log/log-event";
import {
	LOG_LEVEL,
	LOG_SERVICE,
	logger,
	logRecord,
	thresholdLevel,
} from "@/lib/log/logger";
import { REDACTED } from "@/lib/log/redact";
import { APP_VERSION_FALLBACK } from "@/lib/version";

afterEach((): void => {
	vi.unstubAllEnvs();
	vi.unstubAllGlobals();
});

describe("thresholdLevel", () => {
	it("defaults to info in production and debug elsewhere", (): void => {
		vi.stubEnv("LOG_LEVEL", "");
		vi.stubEnv("NODE_ENV", "production");
		expect(thresholdLevel()).toBe(LOG_LEVEL.INFO);
		vi.stubEnv("NODE_ENV", "development");
		expect(thresholdLevel()).toBe(LOG_LEVEL.DEBUG);
	});

	it("honours LOG_LEVEL in any case", (): void => {
		vi.stubEnv("LOG_LEVEL", "WARN");
		expect(thresholdLevel()).toBe(LOG_LEVEL.WARN);
	});
});

describe("logRecord", () => {
	it("carries level, event, service, version and env, with fields redacted", (): void => {
		vi.stubEnv("NODE_ENV", "test");
		const record = logRecord(LOG_LEVEL.ERROR, LOG_EVENT.QUERY_FAILED, {
			requestId: "req-1",
			token: "secret",
		});
		expect(record).toMatchObject({
			level: LOG_LEVEL.ERROR,
			event: LOG_EVENT.QUERY_FAILED,
			service: LOG_SERVICE,
			version: APP_VERSION_FALLBACK,
			env: "test",
			requestId: "req-1",
			token: REDACTED,
		});
		expect(typeof record.timestamp).toBe("string");
	});
});

describe("logger", () => {
	it("writes one JSON line to stdout on a production server", (): void => {
		vi.stubEnv("NODE_ENV", "production");
		vi.stubEnv("LOG_LEVEL", "");
		vi.stubGlobal("window", undefined);
		const log = vi.spyOn(console, "log").mockImplementation((): void => {});

		logger.warn(LOG_EVENT.CHAT_STREAM_INTERRUPTED, { requestId: "req-2" });

		expect(log).toHaveBeenCalledTimes(1);
		expect(JSON.parse(String(log.mock.calls[0][0]))).toMatchObject({
			level: LOG_LEVEL.WARN,
			event: LOG_EVENT.CHAT_STREAM_INTERRUPTED,
			requestId: "req-2",
		});
	});

	it("drops lines below the threshold and writes readable lines in the browser", (): void => {
		vi.stubEnv("LOG_LEVEL", "info");
		const debug = vi.spyOn(console, "debug").mockImplementation((): void => {});
		const error = vi.spyOn(console, "error").mockImplementation((): void => {});

		logger.debug(LOG_EVENT.QUERY_FAILED);
		logger.error(LOG_EVENT.RENDER_FAILED, { digest: "abc" });

		expect(debug).not.toHaveBeenCalled();
		expect(error).toHaveBeenCalledWith(
			LOG_EVENT.RENDER_FAILED,
			expect.objectContaining({ digest: "abc" }),
		);
	});
});
