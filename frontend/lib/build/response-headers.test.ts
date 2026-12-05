import { describe, expect, it } from "vitest";

import { ALL_PATHS, responseHeaders } from "@/lib/build/response-headers";

const ROBOTS_HEADER = { key: "X-Robots-Tag", value: "noindex, nofollow" };

describe("responseHeaders", () => {
	it("keeps every response of the private app out of search indexes", async (): Promise<void> => {
		const rules = await responseHeaders();
		expect(rules).toHaveLength(1);
		expect(rules[0].source).toBe(ALL_PATHS);
		expect(rules[0].headers).toContainEqual(ROBOTS_HEADER);
	});
});
