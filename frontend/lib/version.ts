export const APP_VERSION_FALLBACK = "dev";

export const appVersion = (): string =>
	process.env.APP_VERSION || APP_VERSION_FALLBACK;
