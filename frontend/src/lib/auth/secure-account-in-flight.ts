// src/lib/auth/secure-account-in-flight.ts
/**
 * Gói socket việc 1 lượt 3 (G — Codex Q-5 SỬA 2, owner 12-12-2026): "tab NÀY đang chờ phản hồi `POST
 * /api/security/secure-account` của chính nó".
 *
 * Vì sao: máy chủ thu hồi phiên (`force_logout_*`) rồi phát `password_change_required` cho MỌI socket của tài khoản, cả hai
 * TRƯỚC khi trả phản hồi HTTP (`Backend_FastAPI/app/routers/security.py`, `secure_account`). Socket nhận
 * `password_change_required` thì tải ngay trang form đổi mật khẩu — nếu tab chưa có phản hồi HTTP, nó rời trang Bảo mật
 * trước khi biết máy chủ GIỮ phiên này (`relogin_required = false` ⇒ form dùng được) hay THU HỒI cả phiên này
 * (`relogin_required = true` ⇒ form vô dụng; phải dọn phiên + hẹn giờ đăng nhập lại — và từ lượt này máy chủ không còn tự
 * xoá cookie, nên bỏ lỡ bước ấy là để lại cookie đã thu hồi). Sự kiện socket gửi tới phòng của cả TÀI KHOẢN, không mang câu
 * trả lời ấy; phản hồi HTTP mới là câu trả lời của máy chủ CHO CHÍNH tab đã gửi ⇒ trong lúc chờ, phản hồi HTTP quyết,
 * socket hoãn lệnh điều hướng của nó.
 *
 * Tầng chủ sở hữu: tab gửi yêu cầu (phía giao diện). Máy chủ không đổi được thứ tự mà không nới F128 (cắt socket ngay khi
 * cờ đổi mật khẩu bật) hoặc biến lần cắt thành "cắt không báo trước" (đưa tab sang `/session-refresh`).
 *
 * Trạng thái nằm ở module — mỗi tab một bản, KHÔNG dùng chung giữa tab: tab khác không gửi yêu cầu này, socket của chúng đi
 * lối cũ (lệnh thu hồi tới trước đã dọn tab ⇒ dấu socket cũ chặn điều hướng; phiên được giữ ⇒ tới form).
 */

let pendingRequests = 0;
let deferredNavigation: (() => void) | null = null;

/** Kết cục của MỘT yêu cầu: `failed` = không có phản hồi thành công (mạng, 4xx/5xx). */
export type SecureAccountRequestOutcome = "succeeded" | "failed";

/**
 * Đánh dấu tab bắt đầu chờ phản hồi; trả hàm báo kết cục (gọi nhiều lần chỉ tính lần đầu). Khi yêu cầu CUỐI CÙNG đang chờ
 * kết thúc:
 *  - `succeeded`: BỎ lệnh điều hướng đã hoãn — phản hồi HTTP quyết (`secureAccountOutcome`): giữ phiên ⇒ trang tự tới form
 *    sau 2 s; thu hồi cả phiên này ⇒ dọn phiên + hẹn giờ đăng nhập lại;
 *  - `failed`: không có câu trả lời nào ⇒ chạy lệnh đã hoãn (lệnh tự kiểm lại phiên lúc chạy — xem `lib/socket/client.ts`).
 */
export function beginSecureAccountRequest(): (outcome: SecureAccountRequestOutcome) => void {
  pendingRequests += 1;
  let settled = false;
  return (outcome) => {
    if (settled) return;
    settled = true;
    pendingRequests = Math.max(0, pendingRequests - 1);
    if (pendingRequests > 0) return;
    const navigation = deferredNavigation;
    deferredNavigation = null;
    if (outcome === "failed" && navigation && pendingRequests > 0) navigation();
  };
}

/**
 * Lối điều hướng tới form đổi mật khẩu của socket: tab đang chờ phản hồi của chính nó ⇒ hoãn (giữ lệnh MỚI NHẤT); không ⇒
 * chạy ngay.
 */
export function navigateUnlessSecureAccountPending(navigate: () => void): void {
  if (pendingRequests > 0) {
    deferredNavigation = navigate;
    return;
  }
  navigate();
}
