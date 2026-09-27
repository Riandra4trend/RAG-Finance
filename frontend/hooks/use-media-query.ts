"use client";

import { useCallback, useSyncExternalStore } from "react";

/** Subscribe to a CSS media query; false during server rendering. */
export function useMediaQuery(query: string): boolean {
  const subscribe = useCallback(
    (notify: () => void) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", notify);
      return () => list.removeEventListener("change", notify);
    },
    [query],
  );
  return useSyncExternalStore(
    subscribe,
    () => window.matchMedia(query).matches,
    () => false,
  );
}

export const WIDE_LAYOUT_QUERY = "(min-width: 1280px)";
export const DESKTOP_QUERY = "(min-width: 1024px)";
