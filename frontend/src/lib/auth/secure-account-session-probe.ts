// src/lib/auth/secure-account-session-probe.ts
/**
 * Gói socket việc 1 lượt 4 (T3 — owner 12-12-2026, Codex rà phần chênh lần 8 Q-5): hỏi máy chủ phiên của tab còn được
 * nhận không — dùng khi yêu cầu "Bảo mật tài khoản" MẤT phản hồi mà socket đã báo `password_change_required` (lệnh tới
 * form đang hoãn, `secure-account-in-flight.ts`).
 *
 * Vì sao cần hỏi: máy chủ có thể đã commit — thu hồi CẢ phiên này (`relogin_required = true`) và phát
 * `password_change_required` — rồi phản hồi mới mất (`Backend_FastAPI/app/routers/security.py`, `secure_account`: commit →
 * phát thu hồi → phát buộc đổi mật khẩu → trả phản hồi). Đưa tab tới form lúc ấy là tới một form vô dụng.
 *
 * Hỏi `GET /api/users/me`: một trong hai route máy chủ vẫn cho qua khi đang buộc đổi mật khẩu
 * (`Backend_FastAPI/app/core/password_change.py`, `ALLOWED_ROUTES`), nên:
 *  - 2xx ⇒ phiên còn sống (máy chủ GIỮ phiên này) ⇒ `true`, lệnh hoãn được chạy;
 *  - 401 ⇒ interceptor của API client đi lối hết phiên chung: refresh; refresh 401 (phiên đã thu hồi) ⇒ dọn + tải
 *    `/login?force_login=true`. Lời hỏi bị từ chối ⇒ `false` — tab KHÔNG tới form;
 *  - lỗi khác / request bị chặn (cờ chặn đã bật) ⇒ `false`: không điều hướng; request kế tiếp tự định tuyến.
 *
 * Nạp `@/lib/api/client` lúc GỌI (không nạp sẵn): tệp này nằm trên đường nạp của `lib/socket/client.ts`, nơi không cần
 * (và nhiều bộ test không dựng) cả axios client.
 */
import { API_ENDPOINTS } from "@/lib/api/endpoints";

export async function confirmSessionStillOpen(): Promise<boolean> {
  try {
    const { api } = await import("@/lib/api/client");
    await api.get(API_ENDPOINTS.USERS.ME);
    return true;
  } catch {
    return false;
  }
}
