// @vitest-environment jsdom
/**
 * Trang Cài đặt › Mật khẩu hiện tiêu đề "Đổi mật khẩu" đúng MỘT lần (nghiệm thu 08-12-2026: tiêu đề thẻ `CardTitle` của trang + tiêu đề
 * `h2` của `ChangePasswordForm` ⇒ hai lần; Codex gói dọn K5; owner chọn sửa trong gói dọn).
 *
 * Dựng TRANG THẬT (`page.tsx`) với `ChangePasswordForm` THẬT; giả `useAuth`, router và API phiên giống
 * `ChangePasswordForm.chu-thuong.test.tsx`.
 *  - p1: đúng một phần tử (không kể nút) có chữ "đổi mật khẩu" — so KHÔNG phân biệt hoa / thường, để một tiêu đề trùng viết hoa kiểu cũ
 *        ("Đổi Mật Khẩu") cũng bị đếm; phần tử ấy là tiêu đề `h2` của biểu mẫu.
 *  - p2: đối chứng — nút gửi "Đổi mật khẩu" vẫn có (bộ lọc bỏ nút không làm ca p1 xanh rỗng).
 *
 * Biến thể phá dự kiến: trả `CardTitle` "Đổi mật khẩu" về trang ⇒ p1 ĐỎ (2); `CardTitle` "Đổi Mật Khẩu" ⇒ p1 ĐỎ (2).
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

import SettingsPasswordPage from "./page";

const CHU_TIEU_DE = /^\s*đổi mật khẩu\s*$/i;

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SettingsPasswordPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  authState.user = { password_reset_required: false };
});

describe("Trang Cài đặt › Mật khẩu — tiêu đề 'Đổi mật khẩu' chỉ một lần", () => {
  it("p1 đúng MỘT phần tử (không kể nút) mang chữ 'đổi mật khẩu' (không phân biệt hoa / thường), và đó là h2 của biểu mẫu", () => {
    renderPage();
    const tieuDe = screen.queryAllByText(CHU_TIEU_DE, { ignore: "button, button *, script, style" });
    expect(tieuDe.map((el) => el.tagName)).toEqual(["H2"]);
  });

  it("p2 đối chứng: nút gửi 'Đổi mật khẩu' vẫn hiện", () => {
    renderPage();
    expect(screen.getByRole("button", { name: "Đổi mật khẩu" })).toBeTruthy();
  });
});
