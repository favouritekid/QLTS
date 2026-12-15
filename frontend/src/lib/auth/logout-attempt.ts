/**
 * Việc 1 bước 7 (I14 / I15 / Đ2 / W3) — một lần gửi lệnh đăng xuất và lối "Thử lại" khi máy chủ CHƯA xác nhận.
 *
 * Lượt 1 bỏ việc xoá cookie ở lớp đầu web ⇒ `/login?force_login=true` không còn đăng xuất được gì. Đăng xuất hỏng mà rời trang
 * là để phiên sống trong khi người dùng tưởng đã thoát. Vì vậy (owner): Ở LẠI, hiện hộp thoại "Chưa xác nhận được việc đăng
 * xuất. Vui lòng thử lại." với MỘT nút "Thử lại".
 *
 * Kết quả POST `/auth/logout` (lần đầu lẫn lần gửi lại):
 *  - phiên đã đổi trong lúc chờ (dấu cũ, hoặc bộ chặn đã gắn dấu "phiên cũ" lên lỗi) ⇒ trang kiểm phiên, ghi `logout-failed`;
 *  - 2xx ⇒ `logout-success`, `/login` trần (máy chủ đã xoá cookie);
 *  - 401 ⇒ `logout-failed`, `/login` trần (phiên đã chết ở máy chủ);
 *  - 403 mã chống giả mạo (`CSRF_*`) ⇒ `logout-failed`, hộp thoại loại "qua trang làm mới" (cần mã MỚI trước khi gửi lại);
 *  - còn lại (mạng, 5xx, 403 khác) ⇒ `logout-failed`, hộp thoại loại "gửi lại".
 *
 * "Thử lại" CHỈ hành động khi CHỨNG MINH được vẫn là phiên lúc bấm "Đăng xuất" (`provesSameSession` — chặt: bộ nhớ ném / kỷ
 * nguyên rỗng / thế hệ tab đổi ⇒ không chứng minh được). Không chứng minh được ⇒ trang kiểm phiên, không gửi gì (owner D7: chỉ
 * gửi lệnh đăng xuất khi phiên đã được xác nhận). Không có lối tự gửi lại sau khi tải trang.
 */
import { create } from "zustand";

import { api } from "@/lib/api/client";
import { isCSRFError } from "@/lib/api/csrf";
import { API_ENDPOINTS } from "@/lib/api/endpoints";
import { isStaleSessionRequestError, noteSessionTransition } from "@/lib/api/refresh";
import { isStaleSessionStamp, provesSameSession, type SessionStamp } from "@/lib/api/session-flags";

import { buildLoginRedirect } from "./login-redirect";
import { goToSessionRefresh } from "./session-refresh-url";

export const LOGOUT_NOT_CONFIRMED_MESSAGE = "Chưa xác nhận được việc đăng xuất. Vui lòng thử lại.";

const RESEND_AFTER_RELOAD_KEY = "qlts_logout_resend";

export type LogoutRetryKind = "resend" | "reload-via-session-refresh";

interface LogoutRetryState {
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

function showRetry(stamp: SessionStamp, kind: LogoutRetryKind): void {
  useLogoutRetry.setState({ open: true, stamp, kind, sending: false });
}

/** Rời sang trang kiểm phiên của lớp đầu web — phiên sống ⇒ trang chủ theo vai; chết ⇒ ô đăng nhập. */
async function leaveForSessionCheck(): Promise<void> {
  await noteSessionTransition("logout-failed").catch(() => undefined);
  window.location.href = buildLoginRedirect(null, { forceLogin: true });
}

function readFailure(error: unknown): { status?: number; errorCode?: string } {
  if (!error || typeof error !== "object") return {};
  const response = (error as { response?: { status?: unknown; data?: unknown } }).response;
  const status = typeof response?.status === "number" ? response.status : undefined;
  const data = response?.data as { error_code?: unknown } | null | undefined;
  const errorCode = typeof data?.error_code === "string" ? data.error_code : undefined;
  return { status, errorCode };
}

/** Gửi POST `/auth/logout` một lần và xử lý kết quả. Không bao giờ ném. */
export async function attemptLogout(stamp: SessionStamp): Promise<void> {
  if (isStaleSessionStamp(stamp)) {
    await leaveForSessionCheck();
    return;
  }

  let confirmed = false;
  let failure: unknown = null;
  try {
    await api.post(API_ENDPOINTS.AUTH.LOGOUT, {}, { withCredentials: true });
    confirmed = true;
  } catch (error) {
    failure = error;
  }

  // Phiên đổi trong lúc POST bay (tab khác đăng nhập): kết quả nói về phiên CŨ — không kết luận "đã đăng xuất".
  if (isStaleSessionStamp(stamp) || (!confirmed && isStaleSessionRequestError(failure))) {
    await leaveForSessionCheck();
    return;
  }

  if (confirmed) {
    await noteSessionTransition("logout-success").catch(() => undefined);
    useLogoutRetry.setState({ open: false, sending: false });
    window.location.href = "/login";
    return;
  }

  await noteSessionTransition("logout-failed").catch(() => undefined);
  const { status, errorCode } = readFailure(failure);
  if (status === 401) {
    useLogoutRetry.setState({ open: false, sending: false });
    window.location.href = "/login";
    return;
  }
  if (status === 403 && isCSRFError(errorCode)) {
    showRetry(stamp, "reload-via-session-refresh");
    return;
  }
  showRetry(stamp, "resend");
}

/** Nút "Thử lại" của hộp thoại. */
export function retryLogout(): void {
  const { stamp, kind, sending } = useLogoutRetry.getState();
  if (sending) return;
  // Cổng ĐẦU cho cả hai loại (W3.3): không chứng minh được cùng phiên ⇒ không gửi, không sang trang làm mới.
  if (stamp === null || !provesSameSession(stamp)) {
    void leaveForSessionCheck();
    return;
  }
  if (kind === "reload-via-session-refresh") {
    try {
      window.sessionStorage.setItem(RESEND_AFTER_RELOAD_KEY, "1");
    } catch {
      // bộ nhớ chặn: bỏ qua
    }
    goToSessionRefresh(window.location.pathname + window.location.search, { requireNewCsrf: true });
    return;
  }
  useLogoutRetry.setState({ sending: true });
  void attemptLogout(stamp).finally(() => {
    useLogoutRetry.setState({ sending: false });
  });
}

if (typeof window !== "undefined") {
  let resendAfterReload = false;
  try {
    resendAfterReload = window.sessionStorage.getItem(RESEND_AFTER_RELOAD_KEY) !== null;
    window.sessionStorage.removeItem(RESEND_AFTER_RELOAD_KEY);
  } catch {
    resendAfterReload = false;
  }
  if (resendAfterReload) {
    void api.post(API_ENDPOINTS.AUTH.LOGOUT, {}, { withCredentials: true }).catch(() => undefined);
  }
}
