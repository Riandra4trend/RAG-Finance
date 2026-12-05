import { defineCloudflareConfig } from "@opennextjs/cloudflare";
import staticAssetsIncrementalCache from "@opennextjs/cloudflare/overrides/incremental-cache/static-assets-incremental-cache";

import { assertWorkerBuildPlatform } from "./lib/build/worker-platform";

assertWorkerBuildPlatform(process.platform);

const openNextConfig = defineCloudflareConfig({
	incrementalCache: staticAssetsIncrementalCache,
});

export default openNextConfig;
