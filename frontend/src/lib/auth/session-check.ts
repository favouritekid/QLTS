// src/lib/auth/session-check.ts
/**
 * Lớp đầu web hỏi máy chủ "phiên này còn sống không" ở `/login` (việc 1, lượt 1) — hằng và kiểu dùng chung giữa `proxy.ts` và
 * trang đăng nhập. Không import `next/headers` (proxy nạp tệp này) và không import gì khác.
 *
 * Ba kết luận, không có kết luận thứ tư:
 *  - `alive`       — máy chủ trả 200 kèm `id` số ⇒ chuyển trang (đích Đ1);
 *  - `show-form`   — máy chủ trả 401 / 400 / 403 ⇒ hiện ô đăng nhập;
 *  - `unconfirmed` — mọi thứ khác (hết hạn, 5xx, 429, lỗi mạng, thiếu địa chỉ máy chủ, thân hỏng, đồng hồ hỏng) ⇒ trang hiện
 *                    "Chưa xác nhận được phiên đăng nhập", KHÔNG hiện ô (người dùng có thể vẫn đang đăng nhập).
 */

/**
 * REQUEST header proxy gắn cho trang đăng nhập khi kết luận là `unconfirmed`. Proxy luôn XOÁ giá trị client gửi lên trước khi
 * chuyển request xuống trang — trang chỉ tin giá trị do chính proxy đặt.
 */
export const SESSION_CHECK_HEADER = "x-qlts-session-check";

/** Giá trị duy nhất của `SESSION_CHECK_HEADER`. */
export const SESSION_CHECK_UNCONFIRMED = "unconfirmed";

/** Hạn của một lần hỏi (owner chốt 3 giây). Đúng mốc này là ĐÃ hết hạn (`>=`). */
export const SESSION_CHECK_TIMEOUT_MS = 5000;

export type SessionVerdict = "alive" | "show-form" | "unconfirmed";

/**
 * Đồng hồ ĐƠN ĐIỆU (ms) để đo hạn — không dùng `Date.now()`: đồng hồ tường có thể nhảy lùi / nhảy tới giữa chừng.
 *
 * Runtime không có `performance.now`, hoặc nó trả giá trị không hữu hạn (`NaN`, `Infinity`, không phải số) ⇒ `null`. Người gọi
 * coi `null` là "không đo được hạn" ⇒ `unconfirmed` (fail-closed): không đo được thì không được kết luận "còn trong hạn".
 */
export function monotonicNow(): number | null {
  if (typeof performance === "undefined" || performance === null) return null;
  if (typeof performance.now !== "function") return null;
  const t = performance.now();
  // `Number.isFinite` cũng loại giá trị không phải số (runtime lạ trả `undefined`) — không cần vế kiểm kiểu riêng.
  return Number.isFinite(t) ? t : null;
}
