import { appVersion } from "@/lib/version";

export const HEALTH_STATUS = {
	OK: "ok",
} as const;

export type THealthStatus = (typeof HEALTH_STATUS)[keyof typeof HEALTH_STATUS];

export type THealthBody = {
	status: THealthStatus;
	version: string;
};

export const HEALTH_HEADERS: Readonly<Record<string, string>> = {
	"Cache-Control": "no-store",
};

export const healthBody = (): THealthBody => ({
	status: HEALTH_STATUS.OK,
	version: appVersion(),
});
