// @vitest-environment jsdom
/**
 * P3a / R127 câu 3 — tự đổi mật khẩu nhận 409 ("Mật khẩu vừa được thay đổi ở nơi khác. Vui lòng đăng nhập lại.")
 * ⇒ giao diện ĐĂNG XUẤT NGAY (dọn trạng thái phiên + về /login), cùng hàm dọn với nhánh thành công.
 * Đối chứng: lỗi 400 (vd. sai mật khẩu cũ) KHÔNG đăng xuất.
 *
 * Chạy qua hook THẬT `useAuth`; chỉ thay lớp mạng `api`, router và toast.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

const apiPost = vi.hoisted(() => vi.fn());
const apiGet = vi.hoisted(() => vi.fn());
const routerPush = vi.hoisted(() => vi.fn());
const toastError = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: routerPush, replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/settings",
}));

vi.mock("sonner", () => ({
  toast: { error: toastError, success: vi.fn(), warning: vi.fn(), info: vi.fn() },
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

import { useAuthStore } from "@/lib/stores/auth.store";

import { useAuth } from "./useAuth";

const CAU_409 = "Mật khẩu vừa được thay đổi ở nơi khác. Vui lòng đăng nhập lại.";
const nguoi = { id: 25, username: "officer1", role: "officer", password_reset_required: false };

function taoWrapper() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  };
}

function loiHttp(status: number, detail: string) {
  return Object.assign(new Error("Request failed with status code " + status), {
    isAxiosError: true,
    response: { status, data: { detail } },
  });
}

const duLieu = { old_password: "Cu@12345678", new_password: "Moi@12345678", confirm_new_password: "Moi@12345678" };

beforeEach(() => {
  apiPost.mockReset();
  apiGet.mockReset();
  apiGet.mockResolvedValue({ data: nguoi });
  routerPush.mockReset();
  toastError.mockReset();
  useAuthStore.setState({ user: nguoi as never, isAuthenticated: true });
});

describe("Tự đổi mật khẩu — P3a / R127 câu 3", () => {
  it("409 (mật khẩu vừa đổi ở nơi khác) ⇒ hiện câu máy chủ VÀ đăng xuất ngay về /login", async () => {
    apiPost.mockRejectedValueOnce(loiHttp(409, CAU_409));
    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper() });

    act(() => result.current.changePassword(duLieu));

    // Codex P3a K5: phải là `/login?force_login=true` (proxy xoá cookie) — `/login` trần bị proxy đẩy về dashboard.
    await waitFor(() => expect(routerPush).toHaveBeenCalledWith("/login?force_login=true"));
    expect(toastError).toHaveBeenCalledWith(CAU_409);
    expect(useAuthStore.getState().isAuthenticated).toBe(false);
  });

  it("đối chứng: 400 (sai mật khẩu cũ) ⇒ chỉ báo lỗi, KHÔNG đăng xuất", async () => {
    apiPost.mockRejectedValueOnce(loiHttp(400, "Incorrect old password"));
    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper() });

    act(() => result.current.changePassword(duLieu));

    await waitFor(() => expect(toastError).toHaveBeenCalledWith("Incorrect old password"));
    expect(routerPush).not.toHaveBeenCalled(); // không chuyển trang nào (kể cả `/login?force_login=true`)
    expect(useAuthStore.getState().isAuthenticated).toBe(true);
  });
});
