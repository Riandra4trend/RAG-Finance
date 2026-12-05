import { useEffect } from "react";

import { LOG_EVENT } from "@/lib/log/log-event";
import { logger } from "@/lib/log/logger";

export type TRenderError = Error & { digest?: string };

export const useErrorReport = (error: TRenderError): void => {
	useEffect((): void => {
		logger.error(LOG_EVENT.RENDER_FAILED, { digest: error.digest, error });
	}, [error]);
};
