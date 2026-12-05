import { describe, expect, it } from "vitest";

import { GET } from "@/app/health/route";
import { HEALTH_STATUS } from "@/lib/health";
import { APP_VERSION_FALLBACK } from "@/lib/version";

describe("GET /health", () => {
	it("answers with the status and the build version, uncached", async (): Promise<void> => {
		const response = GET();
		expect(response.status).toBe(200);
		expect(response.headers.get("Cache-Control")).toBe("no-store");
		expect(await response.json()).toEqual({
			status: HEALTH_STATUS.OK,
			version: APP_VERSION_FALLBACK,
		});
	});
});
