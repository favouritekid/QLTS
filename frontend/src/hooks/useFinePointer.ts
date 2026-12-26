// src/hooks/useFinePointer.ts
"use client";

import { useSyncExternalStore } from "react";

/**
 * Máy đang dùng CHUỘT (rê được, con trỏ chính xác) hay máy chạm. Phân biệt bằng loại con trỏ, KHÔNG bằng bề rộng màn hình.
 * Biểu thức con trỏ chỉ khai ở đây. Máy chủ (và lúc dựng khung đầu) trả `false` ⇒ bản máy chạm.
 */
const FINE_POINTER_QUERY = "(hover: hover) and (pointer: fine)";

function subscribe(onChange: () => void) {
  if (typeof window.matchMedia !== "function") return () => {};
  const mediaQuery = window.matchMedia(FINE_POINTER_QUERY);
  mediaQuery.addEventListener("change", onChange);
  return () => mediaQuery.removeEventListener("change", onChange);
}

function getSnapshot() {
  return typeof window.matchMedia === "function" && window.matchMedia(FINE_POINTER_QUERY).matches;
}

export function useFinePointer(): boolean {
  return useSyncExternalStore(subscribe, getSnapshot, () => false);
}
