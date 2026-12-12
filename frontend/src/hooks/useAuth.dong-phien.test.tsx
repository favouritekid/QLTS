// @vitest-environment jsdom
/**
 * Gói socket việc 1 lượt 3 (F — Codex Q-5 SỬA 1, owner 12-12-2026): phiên của tab ĐÃ ĐÓNG thì `useAuth` không được chép
 * người dùng từ bộ đệm `/users/me` trở lại store.
 *
 * Cơ chế lỗi: `clearClientAuthState()` xoá store ⇒ effect đồng bộ của `useAuth` chạy lại (store đổi) ⇒ `currentUser` vẫn
 * là bản đệm của phiên vừa chết (truy vấn `["auth","me"]` tắt theo `isAuthenticated` nhưng dữ liệu còn) ⇒ `setUser(A)` ⇒
 * `auth-storage` (persist, dùng chung giữa tab) lại mang A ⇒ lần tải lại sau `onRehydrateStorage` suy ra
 * `isAuthenticated = true` từ chính A.
 *
 * Store THẬT (persist THẬT vào `localStorage`), `clearClientAuthState` THẬT; chỉ giả lớp mạng / router / toast / banner.
 *
 * Biến thể phá dự kiến: bỏ cổng "phiên đã đóng" trong effect ⇒ ca F1 ĐỎ (`auth-storage` mang lại A).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

const apiGet = vi.hoisted(() => vi.fn());
const apiPost = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined, replace: () => undefined, refresh: () => undefined }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/leads",
}));

vi.mock("sonner", () => ({
  toast: { error: () => undefined, success: () => undefined, warning: () => undefined, info: () => undefined },
}));

vi.mock("@/components/layouts/SecurityBanner", () => ({
  triggerBannerCheck: () => undefined,
  triggerSuspiciousLoginBanner: () => undefined,
  SecurityBanner: () => null,
}));

vi.mock("@/lib/api/client", () => ({
  api: {
    get: (...args: unknown[]) => apiGet(...args),
    post: (...args: unknown[]) => apiPost(...args),
  },
  setApiLoggedOut: () => undefined,
  isApiLoggedOut: () => false,
}));

import { isApiLoggedOut, setApiLoggedOut } from "@/lib/api/session-flags";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { useAuthStore } from "@/lib/stores/auth.store";
import type { User } from "@/types/api.types";

import { useAuth } from "./useAuth";

const NGUOI_A = {
  id: 25,
  username: "officer1",
  role: "officer",
  password_reset_required: false,
} as unknown as User;

/** Người dùng đang nằm trong `auth-storage` (bản persist dùng chung giữa tab, đọc lại khi tải trang). */
function nguoiTrongAuthStorage(): unknown {
  const raw = window.localStorage.getItem("auth-storage");
  if (raw === null) return null;
  return (JSON.parse(raw) as { state?: { user?: unknown } }).state?.user ?? null;
}

/** MỘT QueryClient cho cả ca (bộ đệm `/users/me` phải sống qua bước dọn — đúng như ngoài đời). */
function taoWrapper() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  };
}

beforeEach(() => {
  window.localStorage.clear();
  setApiLoggedOut(false);
  apiGet.mockResolvedValue({ data: NGUOI_A });
  useAuthStore.setState({ user: NGUOI_A, isAuthenticated: true });
});

afterEach(() => {
  setApiLoggedOut(false);
  useAuthStore.setState({ user: null, isAuthenticated: false });
  window.localStorage.clear();
});

describe("useAuth — phiên đã đóng không được chép lại người dùng cũ vào store", () => {
  it("F1: dọn phiên (cờ chặn bật, store trống) ⇒ effect chạy lại KHÔNG ghi A vào auth-storage", () => {
    renderHook(() => useAuth({ initialData: NGUOI_A }), { wrapper: taoWrapper() });
    expect(
      (nguoiTrongAuthStorage() as { username?: string } | null)?.username,
      "tiền đề: auth-storage đang mang A (phiên còn sống)",
    ).toBe("officer1");

    act(() => {
      clearClientAuthState();
    });

    expect(isApiLoggedOut(), "tiền đề: phiên của tab đã đóng").toBe(true);
    expect(nguoiTrongAuthStorage()).toBeNull();
    expect(useAuthStore.getState().user).toBeNull();
  });
});
