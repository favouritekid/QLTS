// @vitest-environment jsdom
/**
 * Gói C R43 (owner duyệt nguyên câu 28-11-2026) — trang đăng nhập hiện câu
 * theo `?reason=` trên URL.
 *
 * Đích của `hardLogoutSessionMismatch` (cookie thuộc NGƯỜI KHÁC ⇒ đăng xuất
 * hẳn) là `/login?force_login=true&reason=session_mismatch`. Trang phải nói rõ
 * câu đã duyệt; mọi `reason` khác — kể cả mã đang được tạo ở nơi khác như
 * `session_expired` — KHÔNG được ra thêm câu nào, và giá trị thô của query
 * không bao giờ được in lại trên trang.
 *
 * Render `LoginForm` THẬT (không mock `useAuth`), như `LoginForm.gate.test`.
 * Câu được viết lại nguyên văn ở đây, không import từ nguồn.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

// Chỉ mock HẠ TẦNG router (jsdom không có app router).
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(window.location.search),
  usePathname: () => "/login",
}));

import { setApiLoggedOut } from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";
import {
  installFakeIdb,
  removeWebLocks,
} from "@/lib/api/refresh-coordination/test-harness";

import { LoginForm } from "./LoginForm";

const SESSION_MISMATCH_MESSAGE =
  "Phiên đăng nhập trên trình duyệt này đã thay đổi. Vui lòng đăng nhập lại.";

/** Đặt URL, render trang đăng nhập thật và chờ tới khi form hiện ra. */
async function renderLoginAt(search: string) {
  window.history.replaceState({}, "", `/login${search}`);
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <LoginForm />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(screen.getByLabelText(/tên đăng nhập/i)).toBeTruthy());
}

beforeEach(() => {
  window.localStorage.clear();
  installFakeIdb();
  removeWebLocks();
  setApiLoggedOut(false);
  useAuthStore.setState({ user: null, isAuthenticated: false });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("R43 — trang đăng nhập hiện câu theo `reason`", () => {
  it("`?force_login=true&reason=session_mismatch` ⇒ hiện đúng NGUYÊN VĂN câu owner duyệt", async () => {
    await renderLoginAt("?force_login=true&reason=session_mismatch");

    const note = screen.getByRole("status");
    expect(note.textContent).toBe(SESSION_MISMATCH_MESSAGE);
  });

  it.each<[string, string]>([
    ["mã lạ", "khong_biet_gi"],
    ["mã đang được tạo ở nơi khác nhưng CHƯA duyệt câu", "session_expired"],
    ["khác hoa/thường", "SESSION_MISMATCH"],
    ["tên thuộc tính của Object: constructor", "constructor"],
    ["tên thuộc tính của Object: __proto__", "__proto__"],
    ["thẻ HTML", "<b>x</b>"],
  ])("`reason` không nằm trong danh sách trắng (%s) ⇒ không khung báo, không in lại giá trị thô", async (_ten, reason) => {
    await renderLoginAt(`?force_login=true&reason=${encodeURIComponent(reason)}`);

    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByText(SESSION_MISMATCH_MESSAGE)).toBeNull();
    expect(document.body.textContent).not.toContain(reason);
  });

  it("`?force_login=true` không kèm `reason` (các lối đăng xuất khác) ⇒ không khung báo", async () => {
    await renderLoginAt("?force_login=true");

    expect(screen.queryByRole("status")).toBeNull();
  });

  it("gõ vào ô tên đăng nhập ⇒ khung báo tắt (cùng cách tắt với câu 'phiên xác thực đã hết hạn')", async () => {
    await renderLoginAt("?force_login=true&reason=session_mismatch");
    expect(screen.getByRole("status").textContent).toBe(SESSION_MISMATCH_MESSAGE);

    fireEvent.change(screen.getByLabelText(/tên đăng nhập/i), {
      target: { value: "officer1" },
    });

    expect(screen.queryByRole("status")).toBeNull();
  });
});
