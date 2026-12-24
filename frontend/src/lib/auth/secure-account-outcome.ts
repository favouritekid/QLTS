/**
 * Kết quả "Bảo mật tài khoản" (POST /api/security/secure-account) — MỘT nguồn
 * cho hai màn hình (Cài đặt › Bảo mật, Lịch sử đăng nhập).
 *
 * Backend quyết định, FE chỉ hiển thị (thin client):
 *  - `relogin_required = false`: phiên hiện tại được GIỮ, các phiên khác bị thu
 *    hồi ⇒ chuyển sang trang cài đặt để đổi mật khẩu.
 *  - `relogin_required = true`: backend KHÔNG xác định được phiên hiện tại nên
 *    đã thu hồi MỌI phiên (kể cả phiên này) — phản hồi KHÔNG xoá cookie (cookie
 *    còn lại thuộc phiên đã thu hồi, mọi lần dùng đều 401) ⇒ phải đăng
 *    nhập lại. Điều hướng bằng tải trang đầy đủ tới `/login?force_login=true` —
 *    trang kiểm phiên của lớp đầu web (việc 1: lớp đầu web không xoá cookie nào;
 *    phiên chết ⇒ ô đăng nhập, tab khác vừa đăng nhập ⇒ trang chủ của phiên ấy
 *    ở chế độ chuyển phiên); KHÔNG `router.push("/settings")` (trang ấy sẽ chỉ
 *    401 rồi rơi vào lối `reauth`, vốn dành cho phiên CÒN hiệu lực).
 */
import { markLeavingByForce } from "@/lib/api/session-flags";
import type { SecureAccountResponse } from "@/types/security";
import { FORCED_PASSWORD_CHANGE_URL } from "./forced-password-change";
import { buildLoginRedirect } from "./login-redirect";
import { rememberShownUserFromStore } from "./session-switch-notice";

/** Quãng chờ trước khi tải lại trang đăng nhập — người dùng kịp đọc câu báo (hai màn Bảo mật + đổi mật khẩu thành công). */
export const RELOGIN_DELAY_MS = 2000;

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
 * Việc 1 lượt 2 (I16, SW13 / SW14): rời trang sau "Bảo mật tài khoản" đã thu hồi MỌI phiên. Ghi dấu "người đang hiện" NGAY
 * (trang còn hiện người này), rồi mới hẹn giờ tải tài liệu mới — cùng một hàm cho hai màn.
 */
export function leaveAfterSecureAccount(next: { url: string }): void {
  rememberShownUserFromStore();
  setTimeout(() => {
    // Mọi phiên đã bị thu hồi: ở lại trang cũng vô ích.
    markLeavingByForce();
    window.location.assign(next.url);
  }, RELOGIN_DELAY_MS);
}
