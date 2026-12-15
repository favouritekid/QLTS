// src/app/(auth)/login/page.tsx
import { headers } from "next/headers";
import { Metadata } from "next";

import { LoginForm } from "@/components/forms/LoginForm";
import { SessionCheckUnconfirmed } from "@/components/forms/SessionCheckUnconfirmed";
import { SESSION_CHECK_HEADER, SESSION_CHECK_UNCONFIRMED } from "@/lib/auth/session-check";

export const metadata: Metadata = {
  title: "Login",
  description: "Login to your account",
};

/**
 * Việc 1, lượt 1 (I11): proxy hỏi máy chủ trước khi cho trang này hiện. Không có câu trả lời dứt khoát ⇒ proxy gắn request header
 * `SESSION_CHECK_HEADER: unconfirmed` (và xoá giá trị client tự gửi ở mọi lối) ⇒ trang hiện "Chưa xác nhận được phiên đăng nhập",
 * KHÔNG mount `LoginForm` (cổng của nó dọn state client và báo chuyển phiên ngay khi mount).
 */
export default async function LoginPage() {
  const verdict = (await headers()).get(SESSION_CHECK_HEADER);
  if (verdict === SESSION_CHECK_UNCONFIRMED) {
    return (
      <>
        <SessionCheckUnconfirmed />
        <div hidden>
          <LoginForm />
        </div>
      </>
    );
  }
  return <LoginForm />;
}
