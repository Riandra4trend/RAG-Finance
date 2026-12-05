import type { NextConfig } from "next";

type THeaderRules = Awaited<ReturnType<NonNullable<NextConfig["headers"]>>>;

type THeader = { key: string; value: string };

export const ALL_PATHS = "/:path*";

export const RESPONSE_HEADERS: Readonly<Record<string, string>> = {
	"X-Robots-Tag": "noindex, nofollow",
	"X-Content-Type-Options": "nosniff",
	"X-Frame-Options": "DENY",
	"Referrer-Policy": "strict-origin-when-cross-origin",
	"Permissions-Policy": "camera=(), microphone=(), geolocation=()",
};

export const responseHeaders = async (): Promise<THeaderRules> => [
	{
		source: ALL_PATHS,
		headers: Object.entries(RESPONSE_HEADERS).map(
			([key, value]): THeader => ({ key, value }),
		),
	},
];
