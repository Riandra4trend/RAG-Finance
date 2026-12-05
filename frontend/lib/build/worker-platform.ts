const UNSUPPORTED_PLATFORM = "win32";

export const WORKER_PLATFORM_PROBLEM =
	"The Cloudflare Worker cannot be built on Windows: OpenNext writes Windows paths into its server chunk table, so every server-rendered route would answer 500. Run npm run preview or npm run deploy from WSL, macOS or Linux, or let Cloudflare Workers Builds or CI build it.";

export class EWorkerPlatform extends Error {
	constructor() {
		super(WORKER_PLATFORM_PROBLEM);
		this.name = "EWorkerPlatform";
	}
}

export const assertWorkerBuildPlatform = (platform: string): void => {
	if (platform === UNSUPPORTED_PLATFORM) throw new EWorkerPlatform();
};
