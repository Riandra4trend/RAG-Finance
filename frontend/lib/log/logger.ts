import { appVersion } from "../version";
import type { TLogEvent } from "./log-event";
import { redactFields } from "./redact";

export const LOG_LEVEL = {
	DEBUG: "debug",
	INFO: "info",
	WARN: "warn",
	ERROR: "error",
} as const;

export type TLogLevel = (typeof LOG_LEVEL)[keyof typeof LOG_LEVEL];
export type TLogFields = Readonly<Record<string, unknown>>;
export type TLogMethod = (event: TLogEvent, fields?: TLogFields) => void;
export type TLogger = Readonly<Record<TLogLevel, TLogMethod>>;

export const LOG_SERVICE = "rag-finance-web";

const ENVIRONMENT = {
	PRODUCTION: "production",
	DEVELOPMENT: "development",
} as const;

const LOG_WRITE_FAILED = "log_write_failed";

const LEVEL_RANK: Readonly<Record<TLogLevel, number>> = {
	[LOG_LEVEL.DEBUG]: 10,
	[LOG_LEVEL.INFO]: 20,
	[LOG_LEVEL.WARN]: 30,
	[LOG_LEVEL.ERROR]: 40,
};

const environment = (): string =>
	process.env.NODE_ENV ?? ENVIRONMENT.DEVELOPMENT;

const isProduction = (): boolean => environment() === ENVIRONMENT.PRODUCTION;

const isLogLevel = (value: string): value is TLogLevel => value in LEVEL_RANK;

export const thresholdLevel = (): TLogLevel => {
	const configured = (
		process.env.LOG_LEVEL ?? process.env.NEXT_PUBLIC_LOG_LEVEL
	)?.toLowerCase();
	if (configured && isLogLevel(configured)) return configured;
	return isProduction() ? LOG_LEVEL.INFO : LOG_LEVEL.DEBUG;
};

const isServer = (): boolean => typeof window === "undefined";

export const logRecord = (
	level: TLogLevel,
	event: TLogEvent,
	fields: TLogFields,
): Record<string, unknown> => ({
	timestamp: new Date().toISOString(),
	level,
	event,
	service: LOG_SERVICE,
	version: appVersion(),
	env: environment(),
	...redactFields(fields),
});

const emit = (level: TLogLevel, event: TLogEvent, fields: TLogFields): void => {
	const record = logRecord(level, event, fields);
	if (isServer() && isProduction()) {
		console.log(JSON.stringify(record));
		return;
	}
	console[level](event, record);
};

const write = (
	level: TLogLevel,
	event: TLogEvent,
	fields: TLogFields,
): void => {
	if (LEVEL_RANK[level] < LEVEL_RANK[thresholdLevel()]) return;
	try {
		emit(level, event, fields);
	} catch (failure) {
		console.error(LOG_WRITE_FAILED, event, String(failure));
	}
};

export const logger: TLogger = {
	[LOG_LEVEL.DEBUG]: (event, fields = {}): void =>
		write(LOG_LEVEL.DEBUG, event, fields),
	[LOG_LEVEL.INFO]: (event, fields = {}): void =>
		write(LOG_LEVEL.INFO, event, fields),
	[LOG_LEVEL.WARN]: (event, fields = {}): void =>
		write(LOG_LEVEL.WARN, event, fields),
	[LOG_LEVEL.ERROR]: (event, fields = {}): void =>
		write(LOG_LEVEL.ERROR, event, fields),
};
