const PROTOCOL = { HTTPS: "https:", HTTP: "http:" } as const;

const LOOPBACK_HOSTS: ReadonlySet<string> = new Set([
	"localhost",
	"127.0.0.1",
	"[::1]",
]);

const FALSE_FLAGS: ReadonlySet<string> = new Set(["", "0", "false"]);

export const API_BASE_URL_PROBLEM = {
	MISSING:
		"NEXT_PUBLIC_API_BASE_URL is not set. Set it to the API origin, for example https://rag-api.weaveward.com, before building.",
	INVALID:
		"NEXT_PUBLIC_API_BASE_URL is not a valid URL. Set it to the API origin, for example https://rag-api.weaveward.com.",
	NOT_HTTPS:
		"NEXT_PUBLIC_API_BASE_URL must be an https URL in a production build. Outside CI, an http URL on localhost is accepted for a local full-stack run.",
} as const;

export type TApiBaseUrlProblem =
	(typeof API_BASE_URL_PROBLEM)[keyof typeof API_BASE_URL_PROBLEM];

export type TBuildEnv = Readonly<Record<string, string | undefined>>;

export class EBuildConfig extends Error {
	constructor(message: TApiBaseUrlProblem) {
		super(message);
		this.name = "EBuildConfig";
	}
}

const parseUrl = (value: string): URL | null => {
	try {
		return new URL(value);
	} catch {
		return null;
	}
};

const isLoopbackHttp = (url: URL): boolean =>
	url.protocol === PROTOCOL.HTTP && LOOPBACK_HOSTS.has(url.hostname);

export const isContinuousIntegration = (env: TBuildEnv): boolean =>
	[env.CI, env.WORKERS_CI].some(
		(flag): boolean =>
			flag !== undefined && !FALSE_FLAGS.has(flag.trim().toLowerCase()),
	);

export const apiBaseUrlProblem = (
	value: string | undefined,
	allowLoopbackHttp: boolean,
): TApiBaseUrlProblem | null => {
	const trimmed = value?.trim();
	if (!trimmed) return API_BASE_URL_PROBLEM.MISSING;
	const url = parseUrl(trimmed);
	if (!url) return API_BASE_URL_PROBLEM.INVALID;
	if (url.protocol === PROTOCOL.HTTPS) return null;
	return allowLoopbackHttp && isLoopbackHttp(url)
		? null
		: API_BASE_URL_PROBLEM.NOT_HTTPS;
};

export const assertApiBaseUrl = (env: TBuildEnv): void => {
	const problem = apiBaseUrlProblem(
		env.NEXT_PUBLIC_API_BASE_URL,
		!isContinuousIntegration(env),
	);
	if (problem) throw new EBuildConfig(problem);
};
