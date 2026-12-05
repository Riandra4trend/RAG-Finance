import { readFileSync } from "node:fs";

import { LOG_EVENT } from "../log/log-event";
import { logger } from "../log/logger";
import { APP_VERSION_FALLBACK } from "../version";

const MANIFEST_ENCODING = "utf8";
const MISSING_FILE_CODE = "ENOENT";

type TManifest = { version?: unknown };

const isMissingFile = (error: unknown): boolean =>
	typeof error === "object" &&
	error !== null &&
	"code" in error &&
	error.code === MISSING_FILE_CODE;

export const readRootVersion = (manifestPath: string): string => {
	try {
		const manifest = JSON.parse(
			readFileSync(manifestPath, MANIFEST_ENCODING),
		) as TManifest;
		return typeof manifest.version === "string" && manifest.version
			? manifest.version
			: APP_VERSION_FALLBACK;
	} catch (error) {
		if (!isMissingFile(error)) {
			logger.warn(LOG_EVENT.ROOT_VERSION_UNREADABLE, {
				path: manifestPath,
				error,
			});
		}
		return APP_VERSION_FALLBACK;
	}
};
