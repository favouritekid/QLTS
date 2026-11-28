// src/lib/auth/login-reason-message.ts
/**
 * Câu trang đăng nhập hiện khi URL mang `reason=<mã>` (gói C R43, owner duyệt
 * nguyên câu 28-11-2026).
 *
 * Chỉ các mã nằm trong danh sách trắng dưới đây mới ra chữ. Giá trị lạ KHÔNG
 * BAO GIỜ được in lại nguyên văn: query là đầu vào của bất kỳ ai gắn được một
 * đường link, nên trang chỉ được nói những câu mình đã duyệt.
 *
 * Dùng `Map`, không dùng object literal: tra `MAP[reason]` với
 * `reason=constructor` / `__proto__` / `toString` sẽ trả về một HÀM hoặc
 * prototype thay vì `undefined`.
 *
 * Mã của lối `hardLogoutSessionMismatch` lấy từ `SESSION_MISMATCH_REASON` (một
 * nguồn với phía tạo URL). Các mã đang được tạo ở nơi khác (`session_expired`
 * ở `client.ts` / `reauth-after-session-loss.ts`) chưa có câu được duyệt nên
 * KHÔNG nằm ở đây — trang đăng nhập vẫn im lặng với chúng như trước.
 */
import { SESSION_MISMATCH_REASON } from "@/lib/auth/session-identity";

const LOGIN_REASON_MESSAGES: ReadonlyMap<string, string> = new Map([
  [
    SESSION_MISMATCH_REASON,
    "Phiên đăng nhập trên trình duyệt này đã thay đổi. Vui lòng đăng nhập lại.",
  ],
]);

/** Câu cho một `reason` đã duyệt; mọi giá trị khác (kể cả thiếu) ⇒ `null`. */
export function getLoginReasonMessage(
  reason: string | null | undefined,
): string | null {
  if (typeof reason !== "string") return null;
  return LOGIN_REASON_MESSAGES.get(reason) ?? null;
}
