export type TFieldError = {
	field: string;
	message: string;
};

const FIELD_ERRORS_KEY = "errors";
const FIELD_SEPARATOR = ": ";

const isFieldError = (value: unknown): value is TFieldError =>
	typeof value === "object" &&
	value !== null &&
	typeof (value as TFieldError).field === "string" &&
	typeof (value as TFieldError).message === "string";

export const fieldErrorsOf = (
	details: Readonly<Record<string, unknown>> | null,
): TFieldError[] => {
	const errors = details?.[FIELD_ERRORS_KEY];
	return Array.isArray(errors) ? errors.filter(isFieldError) : [];
};

export const fieldErrorText = (error: TFieldError): string =>
	error.field
		? `${error.field}${FIELD_SEPARATOR}${error.message}`
		: error.message;
