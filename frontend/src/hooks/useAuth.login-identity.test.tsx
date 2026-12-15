// @vitest-environment jsdom
/**
 * Gói C R42 (owner 28-11-2026, Codex E2) — sau đăng nhập, kiểm DANH TÍNH của
 * cookie: `/users/me` phải là đúng người vừa đăng nhập. Lệch ⇒ đăng xuất hẳn
 * (dọn state client + `force_login`), KHÔNG bao giờ hiện người B trong khi
 * cookie là của A.
 *
 * Chạy qua CALLER THẬT (`useAuth` → `performLoginExchange` → khoá đăng nhập
 * thật trên IndexedDB giả), ở CẢ HAI lối mở phiên: mật khẩu và xác minh MFA
 * (CLAUDE.md §6). Chỉ thay lớp mạng `api` (không có XHR thật ⇒ `location` giả
 * không cắt request nào) và hạ tầng ngoài React.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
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

import { isApiLoggedOut, setApiLoggedOut } from "@/lib/api/session-flags";
import { installFakeIdb, removeWebLocks } from "@/lib/api/refresh-coordination/test-harness";
import { useAuthStore } from "@/lib/stores/auth.store";

import { useAuth } from "./useAuth";

const nguoiA = { id: 25, username: "officer1", role: "officer", password_reset_required: false };

function wrapper({ children }: { children: ReactNode }) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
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

describe("R42 — kiểm danh tính sau đăng nhập", () => {
  it.each([
    ["mật khẩu", (r: ReturnType<typeof useAuth>) => r.login({ username: "officer1", password: "x" })],
    ["xác minh MFA", (r: ReturnType<typeof useAuth>) => r.verifyMfa({ mfa_token: "tok", code: "123456" })],
  ])("🔴 %s: `/users/me` là NGƯỜI KHÁC ⇒ đăng xuất hẳn (force_login), không hiện người vừa đăng nhập", async (_ten, guiDangNhap) => {
    apiPost.mockResolvedValue({ data: { user: nguoiA } });
    apiGet.mockResolvedValue({ data: { ...nguoiA, id: 99, username: "khac" } });

    const { result } = renderHook(() => useAuth(), { wrapper });
    guiDangNhap(result.current);

    await waitFor(() => expect(window.location.href).not.toBe(""));
    expect(window.location.href).toContain("force_login=true");
    expect(window.location.href).toContain("reason=session_mismatch");
    expect(isApiLoggedOut()).toBe(true);
    expect(useAuthStore.getState().user).toBeNull();
  });

  // Codex rà mã việc 1 (ngoài tiêu chí, thay X306): lệch danh tính ghi dấu "người đang hiện" = người VỪA đăng nhập
  // (`login-exchange.ts` `rememberShownUser(userId)`) TRƯỚC lần dọn. Thiếu dòng ấy, lần dọn thấy kho rỗng và ghi "?": tài liệu
  // sau vẫn ở chế độ chuyển nhưng Hồ sơ không còn biết người cũ để báo "đã chuyển tài khoản".
  it.each([
    ["mật khẩu", (r: ReturnType<typeof useAuth>) => r.login({ username: "officer1", password: "x" })],
    ["xác minh MFA", (r: ReturnType<typeof useAuth>) => r.verifyMfa({ mfa_token: "tok", code: "123456" })],
  ])("%s: `/users/me` là NGƯỜI KHÁC ⇒ dấu qlts_shown_user = id người vừa đăng nhập (không phải '?')", async (_ten, guiDangNhap) => {
    apiPost.mockResolvedValue({ data: { user: nguoiA } });
    apiGet.mockResolvedValue({ data: { ...nguoiA, id: 99, username: "khac" } });
    // Điều kiện của ca: chưa có dấu nào (kho rỗng ⇒ lần dọn tự nó chỉ ghi được "?").
    expect(window.sessionStorage.getItem("qlts_shown_user")).toBeNull();

    const { result } = renderHook(() => useAuth(), { wrapper });
    guiDangNhap(result.current);

    await waitFor(() => expect(window.location.href).not.toBe(""));
    expect(window.location.href).toContain("reason=session_mismatch");
    expect(window.sessionStorage.getItem("qlts_shown_user")).toBe(String(nguoiA.id));
  });

  it("không kiểm được danh tính (`/users/me` hỏng) ⇒ đăng nhập coi như hỏng, KHÔNG xoá cookie", async () => {
    apiPost.mockResolvedValue({ data: { user: nguoiA } });
    apiGet.mockRejectedValue({ isAxiosError: true, response: { status: 503 } });

    const { result } = renderHook(() => useAuth(), { wrapper });
    result.current.login({ username: "officer1", password: "x" });

    await waitFor(() => expect(result.current.loginError).toBeTruthy());
    expect(window.location.href).toBe("");
    expect(useAuthStore.getState().user).toBeNull();
  });

  it("`/users/me` KHỚP ⇒ đăng nhập bình thường", async () => {
    apiPost.mockResolvedValue({ data: { user: nguoiA } });
    apiGet.mockResolvedValue({ data: nguoiA });

    const { result } = renderHook(() => useAuth(), { wrapper });
    result.current.login({ username: "officer1", password: "x" });

    await waitFor(() => expect(useAuthStore.getState().user?.id).toBe(25));
    expect(window.location.href).toBe("");
    expect(isApiLoggedOut()).toBe(false);
  });
});
