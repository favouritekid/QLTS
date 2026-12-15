// src/lib/auth/reauth-after-session-loss.ts
/**
 * Gói C R27 (owner 27-11-2026, Codex Q4) — MỘT lối thoát dùng chung cho
 * "request vẫn 401 SAU khi đã refresh + gửi lại".
 *
 * Hai nơi hỏi cùng một câu và phải ra cùng một đáp án:
 *  - interceptor (`lib/api/client.ts`), cho MỌI request nghiệp vụ;
 *  - `useAuth` (R11), cho query `/users/me`.
 *
 * Đích là `/login?reauth=true&reason=session_expired&redirect=…` — GIỮ
 * `refresh_token`, KHÔNG `force_login`. Lý do: `get_current_user`
 * (`Backend_FastAPI/app/core/deps.py`, nhánh đối chiếu session DB fail-closed
 * ~`:412`) biến cả lỗi DB tạm thời thành CÙNG một 401 `INVALID_TOKEN`, nên 401
 * sau gửi lại chưa chứng minh phiên chết. (Trước việc 1, `force_login` ở đây là
 * xoá phiên 30 ngày của mọi người mỗi lần DB chập; nay lớp đầu web không xoá
 * cookie nào nhưng phân loại giữ nguyên.) (Đường kiểm phiên sau cắt realtime thì
 * owner chọn `force_login` — R18 — và nó tự xử lý, không đi qua hàm này.)
 *
 * Chỉ chạy MỘT lần: `clearClientAuthState()` bật cờ chặn request, và lần gọi
 * sau thấy cờ đó thì trả `false`. Nhiều request cùng hỏng một lúc ⇒ một lần
 * dọn, một lần điều hướng. Tab đã đăng xuất / đang đăng xuất (cờ đã bật) ⇒
 * không làm gì.
 *
 * @param navigate Cách điều hướng. Mặc định: hard navigation (interceptor không
 *   có router). `useAuth` truyền `router.push`.
 * @returns `true` nếu ĐÃ dọn + điều hướng ở lần gọi này.
 */
import { isApiLoggedOut } from "@/lib/api/session-flags";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { buildLoginRedirect } from "@/lib/auth/login-redirect";

export function leaveForReauth(navigate?: (url: string) => void): boolean {
  if (typeof window === "undefined") return false;
  if (isApiLoggedOut()) return false;

  const url = buildLoginRedirect(window.location.pathname + window.location.search, {
    reauth: true,
    reason: "session_expired",
  });
  clearClientAuthState();
  if (navigate) {
    navigate(url);
  } else {
    window.location.href = url;
  }
  return true;
}
