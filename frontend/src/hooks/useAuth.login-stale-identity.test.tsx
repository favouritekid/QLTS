// @vitest-environment jsdom
/**
 * Gói C R48 (owner 28-11-2026, Codex lần 6 Q1) — kết quả kiểm danh tính
 * `/users/me` về SAU một lần đăng nhập khác KHÔNG được dùng: không mở phiên,
 * không đăng xuất. Dấu phiên của lần đăng nhập (thế hệ tab + kỷ nguyên mà
 * CHÍNH lần này ghi) được kiểm lại ở HAI chỗ:
 *  - ngay sau `await fetchMe()` trong `performLoginExchange` (trước mọi quyết
 *    định, kể cả đăng xuất);
 *  - ngay trước `setAuth` trong `onSuccess` của `useAuth` (còn những lần chờ
 *    của React Query giữa hai chỗ).
 *
 * Tab đang ở FORM đăng nhập, chưa có người hiển thị — ca mà listener
 * `storage` không cứu được (nó chỉ điều hướng khi đang hiện một id số).
 * "Tab khác đăng nhập" = ghi kỷ nguyên mới bằng đúng hàm của lần đăng nhập
 * (`writeNewLoginEpoch`); không cài listener ⇒ đo riêng lớp kỷ nguyên.
 *
 * Chạy qua CALLER THẬT (`useAuth` → `performLoginExchange` → khoá đăng nhập
 * thật trên IndexedDB giả). Chỉ thay lớp mạng `api` và hạ tầng ngoài React.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { MutationCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

const apiPost = vi.hoisted(() => vi.fn());
const apiGet = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/login",
}));

vi.mock("sonner", () => ({
  toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

vi.mock("@/components/layouts/SecurityBanner", () => ({
  triggerBannerCheck: vi.fn(),
  triggerSuspiciousLoginBanner: vi.fn(),
  SecurityBanner: () => null,
}));

vi.mock("@/lib/api/client", () => ({
  api: { get: apiGet, post: apiPost },
  setApiLoggedOut: vi.fn(),
  isApiLoggedOut: () => false,
}));

import { setApiLoggedOut, writeNewLoginEpoch } from "@/lib/api/session-flags";
import { installFakeIdb, removeWebLocks } from "@/lib/api/refresh-coordination/test-harness";
import { useAuthStore } from "@/lib/stores/auth.store";

import { useAuth } from "./useAuth";

const nguoiA = { id: 25, username: "officer1", role: "officer", password_reset_required: false };
const NGUOI_B = 99;

function taoWrapper(queryClient: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  };
}

function queryClientThuong() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
}

beforeEach(() => {
  window.localStorage.clear();
  installFakeIdb();
  removeWebLocks();
  setApiLoggedOut(false);
  apiPost.mockReset();
  apiGet.mockReset();
  useAuthStore.setState({ user: null, isAuthenticated: false });
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: { href: "", search: "", pathname: "/login", replace: vi.fn() },
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  setApiLoggedOut(false);
});

describe("R48 / Q1 — `/users/me` về SAU một lần đăng nhập khác", () => {
  it("🔴 cookie đã là của người B (tab khác vừa đăng nhập) ⇒ KHÔNG đăng xuất (không force_login)", async () => {
    apiPost.mockResolvedValue({ data: { user: nguoiA } });
    apiGet.mockImplementation(async () => {
      writeNewLoginEpoch(NGUOI_B); // tab khác đăng nhập B trong lúc chờ
      return { data: { ...nguoiA, id: NGUOI_B, username: "nguoi-b" } };
    });

    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper(queryClientThuong()) });
    result.current.login({ username: "officer1", password: "x" });

    await waitFor(() => expect(result.current.loginError).toBeTruthy());
    expect(window.location.href).toBe("");
  });

  it("phản hồi CỦA CHÍNH người A về muộn (sau khi B đăng nhập) ⇒ KHÔNG mở phiên A", async () => {
    apiPost.mockResolvedValue({ data: { user: nguoiA } });
    apiGet.mockImplementation(async () => {
      writeNewLoginEpoch(NGUOI_B);
      return { data: nguoiA };
    });

    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper(queryClientThuong()) });
    result.current.login({ username: "officer1", password: "x" });

    await waitFor(() =>
      expect(result.current.loginError || useAuthStore.getState().user).toBeTruthy(),
    );
    expect(useAuthStore.getState().user).toBeNull();
  });

  it.each([
    [
      "mật khẩu",
      (r: ReturnType<typeof useAuth>) => r.login({ username: "officer1", password: "x" }),
      (r: ReturnType<typeof useAuth>) => r.loginError,
    ],
    [
      "xác minh MFA",
      (r: ReturnType<typeof useAuth>) => r.verifyMfa({ mfa_token: "tok", code: "123456" }),
      (r: ReturnType<typeof useAuth>) => r.verifyMfaError,
    ],
  ])(
    "🔴 %s: đổi phiên SAU khi kiểm danh tính xong, TRƯỚC `onSuccess` ⇒ KHÔNG `setAuth`",
    async (_ten, guiDangNhap, loiCua) => {
      apiPost.mockResolvedValue({ data: { user: nguoiA } });
      apiGet.mockResolvedValue({ data: nguoiA });
      // Lần chờ của React Query giữa `mutationFn` và `onSuccess` của hook: callback
      // của MutationCache chạy TRƯỚC `onSuccess` của mutation.
      const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        mutationCache: new MutationCache({
          onSuccess: async () => {
            writeNewLoginEpoch(NGUOI_B);
          },
        }),
      });

      const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper(queryClient) });
      guiDangNhap(result.current);

      await waitFor(() =>
        expect(loiCua(result.current) || useAuthStore.getState().user).toBeTruthy(),
      );
      expect(useAuthStore.getState().user).toBeNull();
    },
  );
});
