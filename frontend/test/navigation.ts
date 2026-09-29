import { vi } from "vitest";

/** State behind the global `next/navigation` mock (vitest.setup.ts). */
export const navigation = {
  pathname: "/",
  searchParams: new URLSearchParams(),
  router: { push: vi.fn(), replace: vi.fn(), back: vi.fn(), refresh: vi.fn(), prefetch: vi.fn() },
};

/** Point the mocked router at `pathname?search` and clear recorded router calls. */
export function setMockLocation(pathname: string, search = ""): void {
  navigation.pathname = pathname;
  navigation.searchParams = new URLSearchParams(search);
  for (const fn of Object.values(navigation.router)) fn.mockClear();
}
