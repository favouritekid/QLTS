/**
 * Kết quả "Bảo mật tài khoản" (POST /api/security/secure-account) — MỘT nguồn
 * cho hai màn hình (Cài đặt › Bảo mật, Lịch sử đăng nhập).
 *
 * Backend quyết định, FE chỉ hiển thị (thin client):
 *  - `relogin_required = false`: phiên hiện tại được GIỮ, các phiên khác bị thu
 *    hồi ⇒ chuyển sang trang cài đặt để đổi mật khẩu.
 *  - `relogin_required = true`: backend KHÔNG xác định được phiên hiện tại nên
 *    đã thu hồi MỌI phiên (kể cả phiên này) ⇒ phải đăng nhập lại. Điều hướng
 *    bằng tải trang đầy đủ tới `/login?force_login=true` — đúng lối "cookie
 *    refresh đã chết thật" mà `LoginForm` phân loại; chính lối này (proxy) xoá
 *    cookie — từ lượt 3 backend KHÔNG còn tự xoá trong phản hồi. KHÔNG
 *    `router.push("/settings")` (trang ấy sẽ chỉ 401 rồi rơi vào lối `reauth`,
 *    vốn dành cho phiên CÒN hiệu lực).
 *
 * Gói socket việc 1 lượt 2 (owner 12-12-2026): việc của nhánh `relogin` (dọn
 * ngay, hẹn giờ, quyết lại lúc hẹn giờ chạy) cũng là MỘT lời gọi cho hai màn
 * hình — `startSecureAccountRelogin` dưới đây. Lượt 3: lời GỬI yêu cầu cũng đi
 * qua đây (`sendSecureAccountRequest`) — chụp dấu phiên lúc gửi (A) và báo cho
 * socket biết tab đang chờ câu trả lời của chính nó (G).
 */
import type { SecureAccountResponse } from "@/types/security";
import { captureSessionStamp, isStaleSessionStamp, type SessionStamp } from "@/lib/api/session-flags";
import { clearAuthAndScheduleForceLogin } from "./delayed-force-login";
import { FORCED_PASSWORD_CHANGE_URL } from "./forced-password-change";
import { buildLoginRedirect } from "./login-redirect";
import { beginSecureAccountRequest } from "./secure-account-in-flight";

/** Thời gian giữ câu báo trên màn hình trước khi rời trang — CẢ HAI nhánh (như trước: 2 s). */
export const SECURE_ACCOUNT_MESSAGE_DELAY_MS = 2000;

/** Nhánh `relogin`: thời gian giữ câu báo trên màn hình trước khi rời trang (như trước: 2 s). */
export const SECURE_ACCOUNT_RELOGIN_DELAY_MS = SECURE_ACCOUNT_MESSAGE_DELAY_MS;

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

/** Phản hồi của "Bảo mật tài khoản" kèm dấu phiên lúc GỬI — phiên mà phản hồi này nói tới. */
export interface SecureAccountSendResult {
  response: SecureAccountResponse;
  sentStamp: SessionStamp;
}

/**
 * Gửi "Bảo mật tài khoản" — `mutationFn` của hai màn hình bọc lời gọi mạng của mình bằng hàm này.
 *
 *  - A (lượt 3, Codex Q-1 CHẶN): chụp dấu phiên NGAY TRƯỚC khi gửi, trả kèm phản hồi để nhánh `relogin` quyết bằng dấu ấy
 *    (`startSecureAccountRelogin(sentStamp)`). Chụp ở `onSuccess` là quá muộn: tab khác có thể đã đăng nhập B trong lúc chờ
 *    ⇒ dấu mang kỷ nguyên B ⇒ hẹn giờ thấy "khớp" ⇒ `force_login` xoá cookie của B.
 *  - G (lượt 3, Codex Q-5): đánh dấu tab đang chờ câu trả lời của chính nó (`secure-account-in-flight.ts`) cho tới khi
 *    phản hồi về / hỏng — trong lúc ấy `password_change_required` của socket không tự rời trang. Dấu được gỡ ngay khi lời
 *    gọi mạng xong, trước `onSuccess` — giữa hai bước chỉ có vi tác vụ (React Query gọi `onSuccess` trong cùng chuỗi
 *    promise), sự kiện socket không chen vào được.
 *  - T3 (lượt 4): dấu lúc gửi cũng là CHỦ của trạng thái "đang chờ" — chỉ lệnh socket của CÙNG phiên bị hoãn / bỏ theo
 *    phản hồi này.
 */
export async function sendSecureAccountRequest(
  send: () => Promise<SecureAccountResponse>,
): Promise<SecureAccountSendResult> {
  const sentStamp = captureSessionStamp();
  const settle = beginSecureAccountRequest(sentStamp);
  try {
    const response = await send();
    settle("succeeded");
    return { response, sentStamp };
  } catch (error) {
    settle("failed");
    throw error;
  }
}

/**
 * Nhánh `relogin` của hai màn hình "Bảo mật tài khoản" — gọi SAU khi đã đặt câu báo (`outcome.message`), với dấu phiên lúc
 * GỬI (`sendSecureAccountRequest`).
 *
 * Backend đã thu hồi MỌI phiên (kể cả phiên này), nên ở đây đi đúng lối dùng chung với `SocketHandler`
 * (`clearAuthAndScheduleForceLogin`, `delayed-force-login.ts`):
 *  - quyết bằng dấu lúc gửi TRƯỚC khi dọn (A): tab khác đã đăng nhập sau lúc gửi ⇒ tải lại `/`, không dọn; socket đã dọn
 *    trước (máy chủ phát thu hồi TRƯỚC khi trả phản hồi) ⇒ thôi, hẹn giờ của socket tự quyết;
 *  - còn lại ⇒ dọn phiên NGAY: cờ chặn request bật ⇒ không request nào (kể cả refresh chủ động) đi trong 2 s chờ; sang
 *    thế hệ mới ⇒ phản hồi muộn của phiên vừa chết bị bỏ qua;
 *  - câu báo vẫn đọc được suốt quãng chờ: nó là state cục bộ của màn hình, bước dọn không chạm tới; khung dashboard
 *    KHÔNG có cổng xác thực phía client (`DashboardLayout`), nên store trống không làm trang chuyển hướng / hiện màn chờ;
 *  - hết 2 s: không ai đăng nhập lại ⇒ `/login?force_login=true` (đúng `next.url` của nhánh này — proxy xoá cookie);
 *    tab khác đã đăng nhập ⇒ tải lại về trang chủ, KHÔNG xoá cookie của phiên mới; đang có lần đăng nhập giữ khoá ⇒ hoãn
 *    (B); phiên sống lại trong chính tab ⇒ thôi.
 *
 * Đặt ở đây (không để mỗi màn hình tự gọi `clearAuthAndScheduleForceLogin(2000)`): tệp này đã là MỘT nguồn cho câu báo
 * và đích của hai màn hình; độ trễ và lối rời trang là nửa còn lại của cùng hợp đồng — hai màn hình không thể lệch nhau
 * về độ trễ hay lối đi.
 */
export function startSecureAccountRelogin(sentStamp: SessionStamp): void {
  clearAuthAndScheduleForceLogin(SECURE_ACCOUNT_RELOGIN_DELAY_MS, { sentStamp });
}

/**
 * Nhánh GIỮ phiên (`relogin_required = false`) của hai màn hình — gọi SAU khi đã đặt câu báo, với dấu phiên lúc GỬI.
 * Hết 2 s (câu báo đọc được đủ) mới gọi `goToForm` (màn hình: xoá câu báo + `router.push(next.url)`).
 *
 * Lượt 4 (T3 — owner 12-12-2026, Codex rà phần chênh lần 8 Q-5): ĐÚNG LÚC hẹn giờ chạy, dấu lúc gửi phải còn là phiên
 * hiện tại (`isStaleSessionStamp`: thế hệ của tab + kỷ nguyên đăng nhập dùng chung). Lượt 3 hẹn giờ trần ở từng màn hình:
 * trong 2 s chờ tab mở phiên B (tab khác đăng nhập, cùng tài khoản) ⇒ hẹn giờ của A vẫn đưa B tới form đổi mật khẩu của
 * A. Phiên đã đổi ⇒ không làm gì: phiên mới có lối của nó (phiên B cũng phải đổi mật khẩu thì socket / request của B đưa
 * tới form).
 */
export function startSecureAccountPasswordChange(sentStamp: SessionStamp, goToForm: () => void): void {
  window.setTimeout(() => {
    if (isStaleSessionStamp(sentStamp)) {
      console.warn("[secure-account] Session changed during the message delay; not opening the password form");
      return;
    }
    goToForm();
  }, SECURE_ACCOUNT_MESSAGE_DELAY_MS);
}
