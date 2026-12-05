export const REDACTED = "[redacted]";

const MAX_DEPTH = 4;

const SENSITIVE_KEY =
	/authorization|cookie|passw(or)?d|secret|token|api[-_]?key|credential|session/i;

const TEXT_RULES: readonly (readonly [RegExp, string])[] = [
	[/(\b[a-z][a-z0-9+.-]*:\/\/)[^\s/@]+@/gi, "$1***:***@"],
	[/\bbearer\s+[\w.~+/=-]+/gi, `Bearer ${REDACTED}`],
	[/[\w.%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/gi, "[email]"],
	[
		/(^|[^\w+-])((?:\+\d{1,3}[\s.-]?|0)\d{2,4}[\s.-]?\d{3,4}[\s.-]?\d{3,5})(?![\w-])/g,
		"$1[phone]",
	],
];

export type TRedactedFields = Record<string, unknown>;

export const redactText = (value: string): string =>
	TEXT_RULES.reduce(
		(text, [pattern, replacement]) => text.replace(pattern, replacement),
		value,
	);

const redactError = (error: Error, depth: number): TRedactedFields => ({
	name: error.name,
	message: redactText(error.message),
	...redactFields({ ...error }, depth + 1),
});

export const redactValue = (value: unknown, depth = 0): unknown => {
	if (typeof value === "string") return redactText(value);
	if (typeof value === "bigint") return value.toString();
	if (typeof value !== "object" || value === null) return value;
	if (depth >= MAX_DEPTH) return REDACTED;
	if (value instanceof Error) return redactError(value, depth);
	if (value instanceof Date) return value.toISOString();
	if (Array.isArray(value))
		return value.map((item: unknown): unknown => redactValue(item, depth + 1));
	return redactFields(value as Readonly<Record<string, unknown>>, depth + 1);
};

export const redactFields = (
	fields: Readonly<Record<string, unknown>>,
	depth = 0,
): TRedactedFields =>
	Object.fromEntries(
		Object.entries(fields).map(([key, value]): [string, unknown] => [
			key,
			SENSITIVE_KEY.test(key) ? REDACTED : redactValue(value, depth),
		]),
	);
