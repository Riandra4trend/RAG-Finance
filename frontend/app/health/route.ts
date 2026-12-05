import { HEALTH_HEADERS, healthBody } from "@/lib/health";

export const GET = (): Response =>
	Response.json(healthBody(), { headers: HEALTH_HEADERS });
