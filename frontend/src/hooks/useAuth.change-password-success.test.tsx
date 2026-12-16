// @vitest-environment jsdom
/**
 * Việc 1 lượt 2, bước 8 (W4.2 #5, I21, owner D8) — đổi mật khẩu THÀNH CÔNG ⇒ giữ câu báo 2 giây rồi TẢI LẠI tới `/login` trần.
 *
 * Trước: `router.push("/login")` — chuyển trong ứng dụng, cờ chặn request (sống trên `window`) theo sang trang đăng nhập.
 * Sau: `window.location.assign("/login")` sau `RELOGIN_DELAY_MS` (= 2000, dùng chung với hai màn Bảo mật).
 *
 * Đồng hồ giả, không dùng `waitFor` (nó dựa vào hẹn giờ thật để thăm dò). Mỗi ca một bất biến.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

const apiPost = vi.hoisted(() => vi.fn());
const apiGet = vi.hoisted(() => vi.fn());
const routerPush = vi.hoisted(() => vi.fn());
const routerReplace = vi.hoisted(() => vi.fn());
const toastSuccess = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: routerPush, replace: routerReplace, refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/settings",
}));

vi.mock("sonner", () => ({
  toast: { error: vi.fn(), success: toastSuccess, warning: vi.fn(), info: vi.fn() },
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
    requestSessionStamp: () => flags.captureSessionStamp(),
    readStampOnConfig: () => null,
  };
});

import { setApiLoggedOut } from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";
import { caiLocationGia, cacLan, ghiKyNguyen, type LanDieuHuong } from "@/test/phien-luot2";

import { useAuth } from "./useAuth";

const nguoi = { id: 7, username: "nguoi7", role: "officer", password_reset_required: false };
const duLieu = { old_password: "Cu@12345678", new_password: "Moi@12345678", confirm_new_password: "Moi@12345678" };

let nhatKy: LanDieuHuong[];
let goLai: () => void;

function taoWrapper() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  };
}

/** Bấm đổi mật khẩu rồi cho promise + hẹn giờ 0 ms chạy hết — chưa tới mốc 2 giây. */
async function doiMatKhauThanhCong() {
  apiPost.mockResolvedValueOnce({ data: {} });
  const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper() });
  act(() => result.current.changePassword(duLieu));
  for (let i = 0; i < 5; i += 1) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
  }
}

beforeEach(() => {
  vi.useFakeTimers();
  ({ nhatKy, goLai } = caiLocationGia("http://localhost/settings"));
  window.localStorage.clear();
  window.sessionStorage.clear();
  setApiLoggedOut(false);
  ghiKyNguyen("A", 7);
  apiPost.mockReset();
  apiGet.mockReset();
  apiGet.mockResolvedValue({ data: nguoi });
  routerPush.mockReset();
  routerReplace.mockReset();
  toastSuccess.mockReset();
  useAuthStore.setState({ user: nguoi as never, isAuthenticated: true });
});

afterEach(() => {
  vi.useRealTimers();
  goLai();
});

describe("Đổi mật khẩu thành công — tải lại tới /login sau 2 giây", () => {
  it("CP1: qua mốc 2.000 ms ⇒ location.assign đúng 1 lần; router.push và router.replace 0 lần", async () => {
    await doiMatKhauThanhCong();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });

    expect(cacLan(nhatKy, "assign")).toHaveLength(1);
    expect(routerPush).not.toHaveBeenCalled();
    expect(routerReplace).not.toHaveBeenCalled();
  });

  it("CP2: đích là /login trần (owner: không force_login cho lối này)", async () => {
    await doiMatKhauThanhCong();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });

    expect(cacLan(nhatKy, "assign")).toEqual(["/login"]);
  });

  it("CP3: trước mốc 2.000 ms chưa chuyển trang; câu báo cũ đã hiện", async () => {
    await doiMatKhauThanhCong();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1990);
    });

    expect(toastSuccess).toHaveBeenCalledWith("Đổi mật khẩu thành công! Đang đăng xuất…");
    expect(cacLan(nhatKy, "assign")).toEqual([]);
  });
});
