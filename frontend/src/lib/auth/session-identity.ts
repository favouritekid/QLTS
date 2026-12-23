// src/lib/auth/session-identity.ts
/**
 * Kiểm DANH TÍNH của cookie phiên (gói C R42, owner 28-11-2026, Codex E2).
 *
 * Cookie là của trình duyệt, dùng chung mọi tab, và có thể bị một `Set-Cookie`
 * về muộn ghi đè (refresh của tài khoản A về sau đăng nhập B). Thứ duy nhất nói
 * thật "cookie hiện tại là của ai" là `GET /api/users/me`. Kiểm ở:
 *  - ngay sau đăng nhập / xác minh MFA (`lib/auth/login-exchange.ts`);
 *  - sau một refresh mà phản hồi về khi kỷ nguyên đăng nhập ĐÃ đổi
 *    (`lib/api/refresh.ts`, `runAsLeader`).
 *
 * Lệch ⇒ dọn state phía client (kèm dấu "người đang hiện" — việc 1 lượt 2) +
 * tải tài liệu mới ở `force_login` = trang kiểm phiên của lớp đầu web (việc 1:
 * lớp đầu web KHÔNG xoá cookie nào; cookie của người khác còn sống ⇒ trang chủ
 * của người ấy, ở chế độ chuyển phiên). Không bao giờ để giao diện hiện người B
 * trong khi cookie là của A.
 *
 * Module này KHÔNG import `lib/api/client.ts` (cấm với `refresh.ts`, xem đầu
 * tệp đó) — GET đi thẳng qua axios, như POST refresh.
 */
import axios from "axios";

import { env } from "@/lib/config/env";
import { API_ENDPOINTS } from "@/lib/api/endpoints";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { buildLoginRedirect } from "@/lib/auth/login-redirect";
import { coverScreenForSessionSwitch } from "@/lib/auth/session-switch-cover";

export type IdentityVerdict = "match" | "mismatch" | "unknown";

/**
 * MỘT phép so cho mọi chỗ kiểm danh tính. Không có id mong đợi, hoặc phản hồi
 * không mang id số ⇒ `unknown` (người gọi quyết fail-closed thế nào).
 */
export function compareSessionIdentity(
  me: unknown,
  expectedUserId: number | null | undefined,
): IdentityVerdict {
  if (typeof expectedUserId !== "number") return "unknown";
  const id = (me as { id?: unknown } | null | undefined)?.id;
  if (typeof id !== "number") return "unknown";
  return id === expectedUserId ? "match" : "mismatch";
}

/** `GET /api/users/me` không qua `api` (dùng ở `refresh.ts`). Lỗi ⇒ ném. */
export async function fetchSessionUserDirect(): Promise<unknown> {
  const response = await axios.get(`${env.NEXT_PUBLIC_API_URL}${API_ENDPOINTS.USERS.ME}`, {
    withCredentials: true,
    withXSRFToken: false, // gửi ngay, không chờ đọc `cookieStore` (xem `lib/api/client.ts`)
  });
  return response.data;
}

/**
 * Lý do gắn vào URL đăng nhập. Trang đăng nhập hiện câu cho mã này qua
 * `lib/auth/login-reason-message.ts` (R43); mã lạ thì không hiện gì.
 */
export const SESSION_MISMATCH_REASON = "session_mismatch";

/** Đăng xuất HẲN vì cookie không khớp người dùng đang đăng nhập. */
export function hardLogoutSessionMismatch(): void {
  if (typeof window === "undefined") return;
  clearClientAuthState();
  // R49 (CLAUDE.md §6 — cùng câu hỏi với listener kỷ nguyên): che màn hình
  // TRƯỚC khi điều hướng, dữ liệu đang hiện không còn thấy được lúc chờ trang.
  coverScreenForSessionSwitch();
  window.location.href = buildLoginRedirect(null, {
    forceLogin: true,
    reason: SESSION_MISMATCH_REASON,
  });
}
