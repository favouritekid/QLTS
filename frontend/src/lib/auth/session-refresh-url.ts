/**
 * Đưa tab sang trang làm mới phiên `/session-refresh` — MỘT nơi dựng URL cho mọi lối (socket bị máy chủ cắt không báo trước;
 * hộp thoại đăng xuất nhánh 403 `CSRF_*`).
 *
 * `requireNewCsrf` (việc 1 Đ2 / W3.4): trang làm mới chạy chế độ `csrf=1` — chỉ quay lại trang đích khi có mã chống giả mạo MỚI
 * và chứng minh được vẫn cùng phiên (`app/session-refresh/SessionRefreshBootstrap.tsx`). Tải tài liệu mới (`location.assign`):
 * trạng thái mô-đun của tài liệu cũ (cờ chặn, hộp thoại) không theo sang.
 */
import { isValidRedirect } from "./login-redirect";

export function buildSessionRefreshUrl(current: string, opts: { requireNewCsrf?: boolean } = {}): string {
  const params = new URLSearchParams();
  if (isValidRedirect(current)) params.set("redirect", current);
  if (opts.requireNewCsrf) params.set("csrf", "1");
  const qs = params.toString();
  return qs ? `/session-refresh?${qs}` : "/session-refresh";
}

export function goToSessionRefresh(current: string, opts: { requireNewCsrf?: boolean } = {}): void {
  if (typeof window === "undefined") return;
  window.location.assign(buildSessionRefreshUrl(current, opts));
}
