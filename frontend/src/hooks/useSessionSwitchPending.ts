// src/hooks/useSessionSwitchPending.ts
"use client";

/**
 * Hook: tài liệu này đang ở chế độ chuyển phiên? (việc 1 lượt 2, I18 — `lib/auth/session-switch-notice.ts`).
 * Tách khỏi `session-switch-notice.ts` vì tệp ấy nằm trên đường nhập của Server Component, nơi `next build` từ chối
 * `useSyncExternalStore`. Máy chủ luôn `false` (không có `sessionStorage`).
 */
import { useSyncExternalStore } from "react";

import { isSessionSwitchPending, subscribeSessionSwitch } from "@/lib/auth/session-switch-notice";

export function useSessionSwitchPending(): boolean {
  return useSyncExternalStore(subscribeSessionSwitch, isSessionSwitchPending, () => false);
}
