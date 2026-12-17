// src/lib/stores/logout-retry.store.ts
/**
 * Trạng thái hộp thoại "Chưa xác nhận được việc đăng xuất" — KHAI BÁO store (chuyển từ `lib/auth/logout-attempt.ts`,
 * nợ việc 1 / gói V, V-5: mọi store zustand nằm dưới `lib/stores/`; khoá tĩnh `zustand-chi-trong-lib-stores.static.test.ts`).
 *
 * Chỉ KHAI BÁO ở đây. Mọi hành vi (gửi POST đăng xuất, rẽ nhánh theo mã lỗi, "Thử lại") nằm ở `lib/auth/logout-attempt.ts`
 * — nơi `showRetry` / `attemptLogout` / `retryLogout` ghi vào store này. KHÔNG lưu bền: tài liệu mới không mang lệnh đăng
 * xuất dở dang theo.
 */
import { create } from "zustand";

import type { SessionStamp } from "@/lib/api/session-flags";

export type LogoutRetryKind = "resend" | "reload-via-session-refresh";

export interface LogoutRetryState {
  open: boolean;
  /** Dấu phiên chụp NGAY sau khi dọn trạng thái client của lần bấm "Đăng xuất". */
  stamp: SessionStamp | null;
  kind: LogoutRetryKind;
  sending: boolean;
}

/** Trạng thái hộp thoại — KHÔNG lưu bền: tài liệu mới không mang lệnh đăng xuất dở dang theo. */
export const useLogoutRetry = create<LogoutRetryState>()(() => ({
  open: false,
  stamp: null,
  kind: "resend",
  sending: false,
}));
