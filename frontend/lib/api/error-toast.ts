import { toast } from "sonner";

import {
	type ApiError,
	serverErrorReference,
	toApiError,
} from "@/lib/api/client";
import { STATES_MESSAGE } from "@/lib/messages/states";

const PART_SEPARATOR = " ";

export const errorDescription = (error: ApiError): string | undefined => {
	const reference = serverErrorReference(error);
	const parts = [
		error.suggestedAction,
		reference ? `${STATES_MESSAGE.REFERENCE} ${reference}` : null,
	].filter((part): part is string => Boolean(part));
	return parts.length > 0 ? parts.join(PART_SEPARATOR) : undefined;
};

export const toastError = (error: unknown): void => {
	const apiError = toApiError(error);
	toast.error(apiError.message, { description: errorDescription(apiError) });
};
