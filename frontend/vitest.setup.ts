import "@testing-library/jest-dom/vitest";

import { cleanup, configure } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// findBy*/waitFor default to 1 s, which whole-page renders can exceed on a loaded machine.
configure({ asyncUtilTimeout: 5_000 });

afterEach(() => cleanup());

// Every view reads the URL through next/navigation; tests steer it with `setMockLocation`
// from test/navigation.ts. Setup files run before each test file, so this mock applies to all.
vi.mock("next/navigation", async () => {
  const { navigation } = await import("./test/navigation");
  return {
    usePathname: () => navigation.pathname,
    useSearchParams: () => navigation.searchParams,
    useRouter: () => navigation.router,
    notFound: vi.fn(),
    redirect: vi.fn(),
  };
});
