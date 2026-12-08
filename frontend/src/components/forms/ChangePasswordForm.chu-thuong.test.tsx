// @vitest-environment jsdom
/**
 * "Đổi mật khẩu" — chữ thường như phần còn lại của biểu mẫu (Codex 08-12-2026, nợ 4 của gói câu menu; trước đây viết hoa kiểu cũ
 * "Đổi Mật Khẩu" ở tiêu đề và nút, trong khi nhãn trường là "Mật khẩu hiện tại" / "Mật khẩu mới").
 *
 * Dựng `ChangePasswordForm` THẬT ở chế độ thường (không bị buộc đổi); giả `useAuth`, router và API phiên giống
 * `ChangePasswordForm.forced.test.tsx` (không đổi tệp đó: chữ "Yêu cầu Đổi Mật Khẩu" thuộc chế độ BỊ BUỘC đổi, ngoài phạm vi gói này).
 *  - d1: tiêu đề `h2` của biểu mẫu là "Đổi mật khẩu";
 *  - d2: nút gửi là "Đổi mật khẩu";
 *  - d3: không còn chữ "Đổi Mật Khẩu" nguyên văn ở tiêu đề / nút (hộp xác nhận chỉ dựng khi mở — không nằm trong ca này).
 *
 * Biến thể phá dự kiến: tiêu đề về "Đổi Mật Khẩu" ⇒ d1, d3 ĐỎ; nút về "Đổi Mật Khẩu" ⇒ d2, d3 ĐỎ.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const authState = vi.hoisted(() => ({
  user: null as null | { password_reset_required?: boolean },
}));
const getActiveSessions = vi.hoisted(() => vi.fn(async () => ({ total: 1, sessions: [] })));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(""),
  usePathname: () => "/settings",
}));

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ changePassword: vi.fn(), isLoading: false, user: authState.user }),
}));

vi.mock("@/lib/api/sessions", () => ({ getActiveSessions }));

import { ChangePasswordForm } from "./ChangePasswordForm";

function renderForm() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ChangePasswordForm />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  authState.user = { password_reset_required: false };
});

describe("ChangePasswordForm — chữ 'Đổi mật khẩu' (chế độ thường)", () => {
  it("d1 tiêu đề h2 của biểu mẫu là 'Đổi mật khẩu'", () => {
    renderForm();
    expect(screen.getByRole("heading", { level: 2, name: "Đổi mật khẩu" })).toBeTruthy();
  });

  it("d2 nút gửi là 'Đổi mật khẩu'", () => {
    renderForm();
    expect(screen.getByRole("button", { name: "Đổi mật khẩu" })).toBeTruthy();
  });

  it("d3 không còn chữ 'Đổi Mật Khẩu' nguyên văn (viết hoa kiểu cũ) ở tiêu đề / nút", () => {
    renderForm();
    expect(screen.queryByText("Đổi Mật Khẩu")).toBeNull();
  });
});
