// src/lib/auth/admin-only-denial.ts
/**
 * MỘT nguồn cho câu hỏi "máy chủ từ chối vì người gọi KHÔNG phải Quản trị viên?" — dùng chung cho trang Tham số hệ thống
 * (`admin/system-config/page.tsx`) và trang Nhật ký thao tác (`admin/audit-logs/_components/AuditLogsManager.tsx`). Trước gói
 * "Nhật ký thao tác chỉ Quản trị viên" (11-12-2026) hàm này nằm cục bộ trong trang Tham số hệ thống; tách ra để hai trang
 * không giữ hai bản của cùng một vị từ (CLAUDE.md §7).
 *
 * Khớp: 403 + `error_code = PERMISSION_DENIED` (thân của `require_admin` ở backend — `PermissionDeniedError`).
 * 403 "phải đổi mật khẩu" mang `error_code = HTTP_403` + `detail.code` nên KHÔNG khớp — luồng ấy do interceptor
 * (`lib/api/client.ts`) tự đưa người dùng tới form đổi mật khẩu; trang không chen vào.
 */
import { isAxiosError } from "axios";

export function isAdminOnlyDenial(error: unknown): boolean {
  if (!isAxiosError(error)) return false;
  const response = error.response;
  if (!response || response.status !== 403) return false;
  const body = response.data as { error_code?: unknown } | null | undefined;
  return body?.error_code === "PERMISSION_DENIED";
}
