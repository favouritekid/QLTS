// src/components/forms/SessionCheckUnconfirmed.tsx
"use client";

/**
 * Trang `/login` khi lớp đầu web KHÔNG xác nhận được phiên (việc 1, lượt 1 — I11): hỏi máy chủ quá 3 giây, máy chủ lỗi, lỗi mạng…
 *
 * Thay chỗ ô đăng nhập — KHÔNG hiện ô: người dùng có thể vẫn đang đăng nhập, mời họ đăng nhập lại là mời họ ghi đè một phiên đang
 * sống. Thành phần này cố ý KHÔNG làm gì sau lưng người dùng:
 *  - không hẹn giờ, không tự thử lại, không gọi API;
 *  - không dọn state client (`clearClientAuthState`), không đụng nhật ký refresh, không đụng dấu chuyển tài khoản.
 *
 * "Thử lại" = tải lại trang = MỘT lần hỏi mới ở lớp đầu web (proxy hỏi đúng một lần cho mỗi request).
 */
import { Button } from "@/components/ui/button";

export function SessionCheckUnconfirmed() {
  return (
    <div className="bg-card mx-auto w-full max-w-md space-y-6 rounded border p-6 text-center shadow-md md:p-8">
      <h1 className="text-2xl font-bold font-display">Chưa xác nhận được phiên đăng nhập</h1>
      <Button type="button" onClick={() => {
          window.location.reload();
          void fetch("/api/users/me", { cache: "no-store" });
        }}>
        Thử lại
      </Button>
    </div>
  );
}
