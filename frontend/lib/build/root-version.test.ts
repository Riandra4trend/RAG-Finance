import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { readRootVersion } from "@/lib/build/root-version";
import { LOG_EVENT } from "@/lib/log/log-event";
import { APP_VERSION_FALLBACK } from "@/lib/version";

const MANIFEST = "package.json";

let directory = "";

const manifestPath = (): string => path.join(directory, MANIFEST);

beforeEach((): void => {
	directory = mkdtempSync(path.join(tmpdir(), "root-version-"));
});

afterEach((): void => {
	rmSync(directory, { recursive: true, force: true });
});

describe("readRootVersion", () => {
	it("reads the version of the root package.json", (): void => {
		writeFileSync(manifestPath(), JSON.stringify({ version: "1.1.0" }));
		expect(readRootVersion(manifestPath())).toBe("1.1.0");
	});

	it("falls back quietly when there is no root package.json", (): void => {
		const warn = vi.spyOn(console, "warn").mockImplementation((): void => {});
		expect(readRootVersion(manifestPath())).toBe(APP_VERSION_FALLBACK);
		expect(warn).not.toHaveBeenCalled();
	});

	it("falls back with a warning when the file cannot be parsed", (): void => {
		writeFileSync(manifestPath(), "{ not json");
		const warn = vi.spyOn(console, "warn").mockImplementation((): void => {});
		expect(readRootVersion(manifestPath())).toBe(APP_VERSION_FALLBACK);
		expect(warn).toHaveBeenCalledWith(
			LOG_EVENT.ROOT_VERSION_UNREADABLE,
			expect.objectContaining({ path: manifestPath() }),
		);
	});

	it("falls back when the version is missing", (): void => {
		writeFileSync(manifestPath(), JSON.stringify({ name: "rag-finance" }));
		expect(readRootVersion(manifestPath())).toBe(APP_VERSION_FALLBACK);
	});
});
