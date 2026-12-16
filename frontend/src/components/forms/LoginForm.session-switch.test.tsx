// @vitest-environment jsdom
/**
 * Việc 1 lượt 2, bước 8 (I16) — trang đăng nhập KẾT THÚC chế độ chuyển phiên; trang "Chưa xác nhận được phiên" thì KHÔNG.
 *
 *  - SW5: `LoginForm` dọn dấu "người đang hiện" và tắt chế độ chuyển TRƯỚC khi `LoginFormInner` (nơi DUY NHẤT gọi `useAuth`)
 *    mount — đo bằng bản bọc `useAuth` ghi `isSessionSwitchPending()` ĐÚNG lúc nó được gọi lần đầu.
 *  - SW6: `SessionCheckUnconfirmed` (lớp đầu web chưa xác nhận được phiên) không chạm dấu: người dùng bấm "Thử lại" có thể quay
 *    về đúng trang của người mới, dấu phải còn để báo.
 *
 * Mỗi ca nạp lại mô-đun SAU khi đặt dấu (chế độ chuyển đọc dấu một lần lúc nạp).
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const ghi = vi.hoisted(() => ({ cheDoLucGoiUseAuth: [] as boolean[] }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(window.location.search),
  usePathname: () => "/login",
}));

vi.mock("@/lib/api/refresh", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/api/refresh")>();
  return { ...actual, noteSessionTransition: async () => undefined };
});

vi.mock("@/hooks/useAuth", async (importActual) => {
  const actual = await importActual<typeof import("@/hooks/useAuth")>();
  const notice = await import("@/lib/auth/session-switch-notice");
  return {
    ...actual,
    useAuth: (...args: Parameters<typeof actual.useAuth>) => {
      ghi.cheDoLucGoiUseAuth.push(notice.isSessionSwitchPending());
      return actual.useAuth(...args);
    },
  };
});

import { KHOA_DAU_NGUOI_HIEN } from "@/test/phien-luot2";

async function napMoi() {
  vi.resetModules();
  const { LoginForm } = await import("./LoginForm");
  const { SessionCheckUnconfirmed } = await import("./SessionCheckUnconfirmed");
  const notice = await import("@/lib/auth/session-switch-notice");
  return { LoginForm, SessionCheckUnconfirmed, notice };
}

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.history.replaceState({}, "", "/login");
  ghi.cheDoLucGoiUseAuth = [];
});

describe("Trang đăng nhập và chế độ chuyển phiên", () => {
  it("SW5: LoginForm mount ⇒ dấu bị xoá và chế độ chuyển TẮT trước lần gọi useAuth đầu tiên", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    const m = await napMoi();
    expect(m.notice.isSessionSwitchPending()).toBe(true); // tiền đề: tài liệu nạp ở chế độ chuyển

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <m.LoginForm />
      </QueryClientProvider>,
    );
    await screen.findByLabelText(/tên đăng nhập|username/i);

    expect(ghi.cheDoLucGoiUseAuth.length).toBeGreaterThan(0);
    expect(ghi.cheDoLucGoiUseAuth[0]).toBe(false);
    expect(window.sessionStorage.getItem(KHOA_DAU_NGUOI_HIEN)).toBeNull();
  });

  it("SW6: SessionCheckUnconfirmed mount ⇒ dấu còn nguyên", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    const m = await napMoi();

    render(<m.SessionCheckUnconfirmed />);
    await screen.findByText("Chưa xác nhận được phiên đăng nhập");

    expect(window.sessionStorage.getItem(KHOA_DAU_NGUOI_HIEN)).toBe("7");
    expect(m.notice.isSessionSwitchPending()).toBe(true);
  });
});
