import { ApiError } from "@/lib/api/client";

import type { TLogEvent } from "./log-event";
import { logger, type TLogFields } from "./logger";

export const logFailure = (
	event: TLogEvent,
	error: unknown,
	fields: TLogFields = {},
): void => {
	if (error instanceof ApiError) {
		logger.debug(event, {
			...fields,
			code: error.code,
			status: error.status,
			requestId: error.requestId,
		});
		return;
	}
	logger.error(event, { ...fields, error });
};
