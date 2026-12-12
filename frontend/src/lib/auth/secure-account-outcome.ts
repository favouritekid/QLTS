/**
 * Kết quả "Bảo mật tài khoản" (POST /api/security/secure-account) — MỘT nguồn
 * cho hai màn hình (Cài đặt › Bảo mật, Lịch sử đăng nhập).
 *
 * Backend quyết định, FE chỉ hiển thị (thin client):
 *  - `relogin_required = false`: phiên hiện tại được GIỮ, các phiên khác bị thu
 *    hồi ⇒ chuyển sang trang cài đặt để đổi mật khẩu.
 *  - `relogin_required = true`: backend KHÔNG xác định được phiên hiện tại nên
 *    đã thu hồi MỌI phiên (kể cả phiên này) và xoá cookie xác thực ⇒ phải đăng
 *    nhập lại. Điều hướng bằng tải trang đầy đủ tới `/login?force_login=true` —
 *    đúng lối "cookie refresh đã bị xoá thật" mà `LoginForm` phân loại — để dọn
 *    sạch state phía client; KHÔNG `router.push("/settings")` (trang ấy sẽ chỉ
 *    401 rồi rơi vào lối `reauth`, vốn dành cho phiên CÒN hiệu lực).
 *
 * Gói socket việc 1 lượt 2 (owner 12-12-2026): việc của nhánh `relogin` (dọn
 * ngay, hẹn giờ, quyết lại lúc hẹn giờ chạy) cũng là MỘT lời gọi cho hai màn
 * hình — `startSecureAccountRelogin` dưới đây.
 */
import type { SecureAccountResponse } from "@/types/security";
import { clearAuthAndScheduleForceLogin } from "./delayed-force-login";
import { FORCED_PASSWORD_CHANGE_URL } from "./forced-password-change";
import { buildLoginRedirect } from "./login-redirect";

/** Nhánh `relogin`: thời gian giữ câu báo trên màn hình trước khi rời trang (như trước: 2 s). */
export const SECURE_ACCOUNT_RELOGIN_DELAY_MS = 2000;

export interface SecureAccountOutcome {
  /** Câu báo thành công hiển thị cho người dùng. */
  message: string;
  /**
   * Đích điều hướng sau khi báo. `settings`: form đổi mật khẩu ở chế độ BỊ
   * BUỘC (F131) — backend đã bật cờ, mọi API khác giờ trả 403.
   */
  next: { kind: "settings"; url: string } | { kind: "relogin"; url: string };
}

export function secureAccountOutcome(response: SecureAccountResponse): SecureAccountOutcome {
  if (response.relogin_required) {
    return {
      message:
        `Tài khoản đã được bảo mật. Mọi phiên (${response.sessions_revoked}) đã bị thu hồi, kể cả phiên này. ` +
        "Đang chuyển đến trang đăng nhập...",
      next: { kind: "relogin", url: buildLoginRedirect(null, { forceLogin: true }) },
    };
  }
  return {
    message:
      `Tài khoản đã được bảo mật. ${response.sessions_revoked} phiên đã bị thu hồi. ` +
      "Đang chuyển đến trang đổi mật khẩu...",
    next: { kind: "settings", url: FORCED_PASSWORD_CHANGE_URL },
  };
}

/**
 * Nhánh `relogin` của hai màn hình "Bảo mật tài khoản" — gọi SAU khi đã đặt câu báo (`outcome.message`).
 *
 * Backend đã thu hồi MỌI phiên (kể cả phiên này) và xoá cookie, nên ở đây đi đúng lối dùng chung với `SocketHandler`
 * (`clearAuthAndScheduleForceLogin`, `delayed-force-login.ts`):
 *  - dọn phiên NGAY: cờ chặn request bật ⇒ không request nào (kể cả refresh chủ động) đi trong 2 s chờ; sang thế hệ mới
 *    ⇒ phản hồi muộn của phiên vừa chết bị bỏ qua. Trước lượt này hai màn hình KHÔNG dọn gì trong 2 s ấy;
 *  - câu báo vẫn đọc được suốt quãng chờ: nó là state cục bộ của màn hình, bước dọn không chạm tới; khung dashboard
 *    KHÔNG có cổng xác thực phía client (`DashboardLayout`), nên store trống không làm trang chuyển hướng / hiện màn chờ;
 *    người dùng hiển thị ở đầu trang đọc từ bộ đệm `/users/me` trước (`pickSessionUser`), không đổi;
 *  - hết 2 s: không ai đăng nhập lại ⇒ `/login?force_login=true` (đúng `next.url` của nhánh này); tab khác đã đăng nhập
 *    ⇒ tải lại về trang chủ, KHÔNG xoá cookie của phiên mới; phiên sống lại trong chính tab ⇒ thôi.
 *
 * Đặt ở đây (không để mỗi màn hình tự gọi `clearAuthAndScheduleForceLogin(2000)`): tệp này đã là MỘT nguồn cho câu báo
 * và đích của hai màn hình; độ trễ và lối rời trang là nửa còn lại của cùng hợp đồng — hai màn hình không thể lệch nhau
 * về độ trễ hay lối đi.
 */
export function startSecureAccountRelogin(): void {
  clearAuthAndScheduleForceLogin(SECURE_ACCOUNT_RELOGIN_DELAY_MS);
}
