"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

const THRESHOLD_PX = 80;

/**
 * Keep a scroll container pinned to the bottom while content grows, but only when the
 * reader is already near the bottom. Exposes `isAtBottom` for a "Scroll to latest" control.
 */
export function useStickToBottom<T extends HTMLElement>(contentVersion: unknown) {
  const ref = useRef<T | null>(null);
  const [isAtBottom, setIsAtBottom] = useState(true);
  const atBottomRef = useRef(true);

  const measure = useCallback(() => {
    const node = ref.current;
    if (!node) return;
    const near = node.scrollHeight - node.scrollTop - node.clientHeight <= THRESHOLD_PX;
    atBottomRef.current = near;
    setIsAtBottom(near);
  }, []);

  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    node.addEventListener("scroll", measure, { passive: true });
    return () => node.removeEventListener("scroll", measure);
  }, [measure]);

  useLayoutEffect(() => {
    const node = ref.current;
    if (!node || !atBottomRef.current) return;
    node.scrollTop = node.scrollHeight;
  }, [contentVersion]);

  const scrollToBottom = useCallback(() => {
    const node = ref.current;
    if (!node) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    node.scrollTo({ top: node.scrollHeight, behavior: reduce ? "auto" : "smooth" });
    atBottomRef.current = true;
    setIsAtBottom(true);
  }, []);

  return { ref, isAtBottom, scrollToBottom };
}
