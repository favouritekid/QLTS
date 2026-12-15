// src/app/(auth)/login/LoginGate.tsx
import { headers } from "next/headers";

import { LoginForm } from "@/components/forms/LoginForm";
import { SessionCheckUnconfirmed } from "@/components/forms/SessionCheckUnconfirmed";
import { SESSION_CHECK_HEADER, SESSION_CHECK_UNCONFIRMED } from "@/lib/auth/session-check";

/**
 * Việc 1, lượt 1 (I11): proxy hỏi máy chủ trước khi cho trang `/login` hiện. Không có câu trả lời dứt khoát ⇒ proxy gắn request
 * header `SESSION_CHECK_HEADER: unconfirmed` (và xoá giá trị client tự gửi ở mọi lối) ⇒ hiện "Chưa xác nhận được phiên đăng nhập",
 * KHÔNG mount `LoginForm` (cổng của nó dọn state client và báo chuyển phiên ngay khi mount).
 *
 * Tách khỏi `page.tsx` vì `headers()` là dữ liệu theo request: với `cacheComponents: true` (`next.config.ts`), đọc nó ngoài
 * `<Suspense>` làm `next build` dừng ở bước dựng sẵn trang ("uncached or runtime data during prerendering"). Trang bọc thành phần
 * này trong `<Suspense>`; phần vỏ dựng sẵn chỉ có `fallback`, KHÔNG có ô đăng nhập.
 */
export async function LoginGate() {
  const verdict = (await headers()).get(SESSION_CHECK_HEADER);
  if (verdict === SESSION_CHECK_UNCONFIRMED) {
    return <SessionCheckUnconfirmed />;
  }
  return <LoginForm />;
}
