// @vitest-environment jsdom
/**
 * P3a / R127 câu 3 — tự đổi mật khẩu nhận 409 ("Mật khẩu vừa được thay đổi ở nơi khác. Vui lòng đăng nhập lại.")
 * ⇒ giao diện ĐĂNG XUẤT NGAY (dọn trạng thái phiên + về trang đăng nhập).
 * Đối chứng: lỗi 400 (vd. sai mật khẩu cũ) KHÔNG đăng xuất.
 *
 * Việc 1 lượt 2 (bước 6, V5 / I17):
 *  - H1: 409 về SAU khi tab khác đã đăng nhập (kỷ nguyên đổi) ⇒ chỉ báo "Yêu cầu đổi mật khẩu không hoàn tất", KHÔNG dọn phiên
 *    mới, không chuyển trang.
 *  - H2 (đảo có chủ đích): dấu còn mới ⇒ dọn + `location.assign("/login?force_login=true")` — tải tài liệu MỚI, không còn
 *    `router.push` (cờ chặn request sống trên `window`, chuyển trong ứng dụng thì cờ còn bật ở trang đăng nhập).
 *  - H3: dấu chụp LÚC GỬI — kỷ nguyên đổi TRƯỚC khi bấm thì lần gửi thuộc phiên mới ⇒ đi nhánh H2.
 *  - SW15: tại lúc `location.assign` được gọi, dấu "người đang hiện" đã có (= id người cũ).
 *
 * Chạy qua hook THẬT `useAuth`; chỉ thay lớp mạng `api`, router và toast. Dấu phiên của request lấy bằng "bây giờ" (lỗi giả
 * không mang `config`) — đường bộ chặn `client.ts` thật nằm ở tệp `useAuth.change-password-409.axios.test.tsx`.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

const apiPost = vi.hoisted(() => vi.fn());
const apiGet = vi.hoisted(() => vi.fn());
const routerPush = vi.hoisted(() => vi.fn());
const toastError = vi.hoisted(() => vi.fn());
const demDon = vi.hoisted(() => ({ n: 0 }));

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

vi.mock("@/lib/api/client", async () => {
  const flags = await import("@/lib/api/session-flags");
  return {
    api: { get: apiGet, post: apiPost },
    setApiLoggedOut: vi.fn(),
    isApiLoggedOut: () => false,
    // Lỗi giả không mang `config` ⇒ dấu "bây giờ" (đúng hành vi `requestSessionStamp` thật khi config thiếu khoá dấu).
    requestSessionStamp: () => flags.captureSessionStamp(),
    readStampOnConfig: () => null,
  };
});

// Đếm số lần dọn phiên; vẫn chạy bản thật.
vi.mock("@/lib/auth/clear-client-auth-state", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/auth/clear-client-auth-state")>();
  return {
    ...actual,
    clearClientAuthState: () => {
      demDon.n += 1;
      actual.clearClientAuthState();
    },
  };
});

import { setApiLoggedOut } from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";
import { caiLocationGia, cacLan, ghiKyNguyen, hoan, type LanDieuHuong } from "@/test/phien-luot2";

import { useAuth } from "./useAuth";

const CAU_409 = "Mật khẩu vừa được thay đổi ở nơi khác. Vui lòng đăng nhập lại.";
const CAU_KHONG_HOAN_TAT = "Yêu cầu đổi mật khẩu không hoàn tất";
const nguoi = { id: 7, username: "nguoi7", role: "officer", password_reset_required: false };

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

let nhatKy: LanDieuHuong[];
let goLai: () => void;

beforeEach(() => {
  ({ nhatKy, goLai } = caiLocationGia("http://localhost/settings"));
  window.localStorage.clear();
  window.sessionStorage.clear();
  setApiLoggedOut(false);
  ghiKyNguyen("A", 7);
  apiPost.mockReset();
  apiGet.mockReset();
  apiGet.mockResolvedValue({ data: nguoi });
  routerPush.mockReset();
  toastError.mockReset();
  demDon.n = 0;
  useAuthStore.setState({ user: nguoi as never, isAuthenticated: true });
});

afterEach(() => {
  goLai();
});

describe("Tự đổi mật khẩu — P3a / R127 câu 3", () => {
  it("H2: 409 với dấu còn mới ⇒ hiện câu máy chủ, dọn phiên và TẢI LẠI tới /login?force_login=true (không router.push)", async () => {
    apiPost.mockRejectedValueOnce(loiHttp(409, CAU_409));
    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper() });

    act(() => result.current.changePassword(duLieu));

    await waitFor(() => expect(cacLan(nhatKy, "assign")).toEqual(["/login?force_login=true"]));
    expect(toastError).toHaveBeenCalledWith(CAU_409);
    expect(useAuthStore.getState().isAuthenticated).toBe(false);
    expect(routerPush).not.toHaveBeenCalled();
  });

  it("SW15: tại lúc location.assign (409 dấu mới) được gọi, dấu người đang hiện = id người cũ", async () => {
    apiPost.mockRejectedValueOnce(loiHttp(409, CAU_409));
    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper() });

    act(() => result.current.changePassword(duLieu));

    await waitFor(() => expect(cacLan(nhatKy, "assign")).toHaveLength(1));
    expect(nhatKy.filter((l) => l.kieu === "assign")[0].dau).toBe("7");
  });

  it("H1: 409 về SAU khi tab khác đăng nhập (kỷ nguyên đổi) ⇒ chỉ toast 'không hoàn tất', không dọn, không chuyển trang", async () => {
    const giu = hoan<void>();
    apiPost.mockImplementationOnce(async () => {
      await giu.p;
      throw loiHttp(409, CAU_409);
    });
    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper() });

    act(() => result.current.changePassword(duLieu));
    await waitFor(() => expect(apiPost).toHaveBeenCalledTimes(1));

    // Tab khác đăng nhập trong lúc request đổi mật khẩu đang bay.
    ghiKyNguyen("B", 9);
    giu.giai();

    await waitFor(() => expect(toastError).toHaveBeenCalledWith(CAU_KHONG_HOAN_TAT));
    expect(toastError).toHaveBeenCalledTimes(1);
    expect(demDon.n).toBe(0);
    expect(nhatKy).toEqual([]);
    expect(routerPush).not.toHaveBeenCalled();
  });

  it("H3: kỷ nguyên đổi TRƯỚC khi bấm (gửi ở kỷ nguyên mới) rồi 409 ⇒ đi nhánh H2 (dấu chụp lúc gửi, không lúc dựng hook)", async () => {
    apiPost.mockRejectedValueOnce(loiHttp(409, CAU_409));
    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper() });

    ghiKyNguyen("B", 7);
    act(() => result.current.changePassword(duLieu));

    await waitFor(() => expect(cacLan(nhatKy, "assign")).toEqual(["/login?force_login=true"]));
    expect(demDon.n).toBe(1);
    expect(toastError).not.toHaveBeenCalledWith(CAU_KHONG_HOAN_TAT);
  });

  it("đối chứng: 400 (sai mật khẩu cũ) ⇒ chỉ báo lỗi, KHÔNG đăng xuất", async () => {
    apiPost.mockRejectedValueOnce(loiHttp(400, "Incorrect old password"));
    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper() });

    act(() => result.current.changePassword(duLieu));

    await waitFor(() => expect(toastError).toHaveBeenCalledWith("Incorrect old password"));
    expect(routerPush).not.toHaveBeenCalled();
    expect(nhatKy).toEqual([]); // không chuyển trang nào (kể cả `/login?force_login=true`)
    expect(useAuthStore.getState().isAuthenticated).toBe(true);
  });
});
