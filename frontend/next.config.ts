import path from "node:path";

import type { NextConfig } from "next";
import { PHASE_PRODUCTION_BUILD } from "next/constants";

import { assertApiBaseUrl } from "./lib/build/api-base-url";
import { responseHeaders } from "./lib/build/response-headers";
import { readRootVersion } from "./lib/build/root-version";

const ROOT_MANIFEST = path.join(process.cwd(), "..", "package.json");

const nextConfig = (phase: string): NextConfig => {
  if (phase === PHASE_PRODUCTION_BUILD) assertApiBaseUrl(process.env);
  return {
    reactStrictMode: true,
    poweredByHeader: false,
    output: "standalone",
    env: { APP_VERSION: readRootVersion(ROOT_MANIFEST) },
    headers: responseHeaders,
  };
};

export default nextConfig;
