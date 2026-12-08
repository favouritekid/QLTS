// src/app/(dashboard)/settings/page.tsx
/**
 * ✅ PHASE 1 - WEEK 3 - DAY 1: Settings Password Server Component
 *
 * REFACTOR: Client Component → Server Component
 *
 * Benefits:
 * - Static rendering (no runtime overhead)
 * - Faster initial page load
 * - ChangePasswordForm remains interactive as Client Component
 */

import { ChangePasswordForm } from "@/components/forms/ChangePasswordForm";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

/**
 * Settings Password Page (Server Component)
 * This page only contains the Change Password form.
 * Navigation tabs are in layout.tsx.
 *
 * Không đặt tiêu đề / mô tả ở thẻ: `ChangePasswordForm` tự có tiêu đề `h2` "Đổi mật khẩu" và khung "Lưu ý Bảo mật" (đăng xuất mọi
 * thiết bị). Thẻ có thêm `CardTitle` thì trang hiện "Đổi mật khẩu" HAI lần (nghiệm thu 08-12-2026, Codex gói dọn K5) — khoá ở
 * `page.tieu-de.test.tsx`.
 */
export default function SettingsPasswordPage() {
  return (
    <Card className="max-w-2xl">
      <CardHeader>
        <CardTitle>Đổi Mật Khẩu</CardTitle>
      </CardHeader>
      <CardContent className="pt-4">
        <ChangePasswordForm />
      </CardContent>
    </Card>
  );
}
