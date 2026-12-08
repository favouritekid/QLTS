// @vitest-environment jsdom
/**
 * "Đổi mật khẩu" — chữ thường như phần còn lại của biểu mẫu (Codex 08-12-2026, nợ 4 của gói câu menu; trước đây viết hoa kiểu cũ
 * "Đổi Mật Khẩu" ở tiêu đề và nút, trong khi nhãn trường là "Mật khẩu hiện tại" / "Mật khẩu mới").
 *
 * Dựng `ChangePasswordForm` THẬT; giả `useAuth`, router và API phiên giống `ChangePasswordForm.forced.test.tsx`.
 * Ở chế độ thường (không bị buộc đổi):
 *  - d1: tiêu đề `h2` của biểu mẫu là "Đổi mật khẩu";
 *  - d2: nút gửi là "Đổi mật khẩu";
 *  - d3: không còn chữ "Đổi Mật Khẩu" nguyên văn ở tiêu đề / nút (hộp xác nhận chỉ dựng khi mở — không nằm trong ca này).
 * Ở chế độ BỊ BUỘC đổi (cờ `password_reset_required` của user; owner 08-12 cho đồng bộ hoa-thường, CHỈ chữ hiển thị — hành vi chế độ
 * buộc đổi do `ChangePasswordForm.forced.test.tsx` khoá):
 *  - d4: tiêu đề cảnh báo là "Yêu cầu đổi mật khẩu", không còn "Yêu cầu Đổi Mật Khẩu".
 *
 * Biến thể phá dự kiến: tiêu đề về "Đổi Mật Khẩu" ⇒ d1, d3 ĐỎ; nút về "Đổi Mật Khẩu" ⇒ d2, d3 ĐỎ; cảnh báo buộc đổi về
 * "Yêu cầu Đổi Mật Khẩu" ⇒ d4 ĐỎ (và 2 ca của `ChangePasswordForm.forced.test.tsx` đòi cảnh báo chữ mới — URL `?forced=true`, cờ của user — cũng đỏ).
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

describe("ChangePasswordForm — chữ thường 'Đổi mật khẩu' (chế độ thường) / 'Yêu cầu đổi mật khẩu' (chế độ bị buộc)", () => {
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

  it("d4 chế độ BỊ BUỘC đổi: tiêu đề cảnh báo là 'Yêu cầu đổi mật khẩu' (không còn 'Yêu cầu Đổi Mật Khẩu')", () => {
    authState.user = { password_reset_required: true };
    renderForm();
    expect(screen.getByText("Yêu cầu đổi mật khẩu")).toBeTruthy();
    expect(screen.queryByText("Yêu cầu Đổi Mật Khẩu")).toBeNull();
  });
});
