// src/app/(auth)/login/page.tsx
import { Suspense } from "react";
import { Metadata } from "next";

import { LoginGate } from "./LoginGate";

export const metadata: Metadata = {
  title: "Login",
  description: "Login to your account",
};

/**
 * Việc 1 (I11): quyết định hiện ô đăng nhập hay "Chưa xác nhận được phiên đăng nhập" nằm ở `LoginGate` (đọc request header do
 * proxy gắn). `headers()` là dữ liệu theo request nên PHẢI nằm trong `<Suspense>` khi bật `cacheComponents` — cùng khuôn
 * `reset-password/page.tsx`. `fallback` không mount `LoginForm`: phần vỏ dựng sẵn không được có ô đăng nhập (cổng của nó dọn state
 * client ngay khi mount).
 */
export default function LoginPage() {
  return (
    <Suspense fallback={<div role="status">Đang tải…</div>}>
      <LoginGate />
    </Suspense>
  );
}
