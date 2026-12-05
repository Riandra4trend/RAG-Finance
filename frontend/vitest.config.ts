import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  // Resolves the `@/` alias from tsconfig.json, as Next.js does.
  resolve: { tsconfigPaths: true },
  test: {
    environment: "jsdom",
    setupFiles: ["./vitest.setup.ts"],
    include: ["**/*.test.{ts,tsx}"],
    exclude: ["node_modules/**", ".next/**", ".open-next/**", ".wrangler/**"],
    css: false,
    restoreMocks: true,
    // The page tests render whole views in jsdom; on a busy machine (e.g. next to the backend
    // suite) the 5 s default is too tight for tests that themselves wait up to 5 s.
    testTimeout: 20_000,
  },
});
