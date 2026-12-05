import { describe, expect, it } from "vitest";

import {
	assertWorkerBuildPlatform,
	EWorkerPlatform,
	WORKER_PLATFORM_PROBLEM,
} from "@/lib/build/worker-platform";

describe("assertWorkerBuildPlatform", () => {
	it("refuses Windows with a message that says where to build", (): void => {
		expect((): void => assertWorkerBuildPlatform("win32")).toThrow(
			EWorkerPlatform,
		);
		expect((): void => assertWorkerBuildPlatform("win32")).toThrow(
			WORKER_PLATFORM_PROBLEM,
		);
	});

	it("accepts Linux and macOS", (): void => {
		expect((): void => assertWorkerBuildPlatform("linux")).not.toThrow();
		expect((): void => assertWorkerBuildPlatform("darwin")).not.toThrow();
	});
});
