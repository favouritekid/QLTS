// @vitest-environment jsdom
/**
 * Việc 1 lượt 2, bước 6 (V5 / I17) — 409 đổi mật khẩu qua bộ chặn Axios THẬT (`lib/api/client.ts`).
 *
 * Ba vế kết luận "request của phiên cũ" ở `onError` của `useAuth`, mỗi ca dưới đây chỉ để ĐÚNG MỘT vế bắt được:
 *  - H4-a / H4-b — vế (1) dấu RIÊNG bộ chặn gắn lên lỗi (`isStaleSessionRequestError`): adapter ghi kỷ nguyên B rồi trả 409 ⇒
 *    bộ chặn kết luận "cũ"; ngay sau đó bộ chặn phụ làm `localStorage.getItem` ném ⇒ `onError` KHÔNG đọc lại được kỷ nguyên
 *    (vế 2 và vế 3 coi "không biết" là cùng phiên).
 *  - H5 — vế (2) dấu trên `error.config`: `getItem` ném ĐÚNG lần đọc trong `onMutate` (vế 3 mù); bộ chặn đọc được A ⇒ "mới"
 *    (vế 1 không gắn); bộ chặn phụ ghi kỷ nguyên B SAU bộ chặn ⇒ chỉ dấu trên config (A) so với hiện tại (B) bắt được.
 *
 * Kho để `isAuthenticated: false` để truy vấn `/users/me` không chạy — adapter chỉ thấy đúng request đổi mật khẩu.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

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

import { api } from "@/lib/api/client";
import { isStaleSessionRequestError } from "@/lib/api/refresh";
import { LOGIN_EPOCH_KEY, setApiLoggedOut } from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";
import { caiLocationGia, ghiKyNguyen, taoAdapterGia, type LanDieuHuong } from "@/test/phien-luot2";

import { useAuth } from "./useAuth";

const CAU_409 = "Mật khẩu vừa được thay đổi ở nơi khác. Vui lòng đăng nhập lại.";
const CAU_KHONG_HOAN_TAT = "Yêu cầu đổi mật khẩu không hoàn tất";
const duLieu = { old_password: "Cu@12345678", new_password: "Moi@12345678", confirm_new_password: "Moi@12345678" };

/** Công tắc chặn đọc kỷ nguyên — đọc trong `getItem` giả. */
const chan = { nem: false, nemMotLan: false };
/** Bộ chặn phụ (đăng ký SAU bộ chặn của `client.ts`) ghi gì đã thấy. */
const boChanPhu: { cu: boolean[]; viec: "chan-doc" | "ghi-B" } = { cu: [], viec: "chan-doc" };

let nhatKy: LanDieuHuong[];
let goLai: () => void;
let adapterGoc: typeof api.defaults.adapter;
let maBoChanPhu: number;

function taoWrapper() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  };
}

beforeEach(() => {
  ({ nhatKy, goLai } = caiLocationGia("http://localhost/settings"));
  window.localStorage.clear();
  window.sessionStorage.clear();
  setApiLoggedOut(false);
  ghiKyNguyen("A", 7);
  chan.nem = false;
  chan.nemMotLan = false;
  boChanPhu.cu = [];
  demDon.n = 0;
  routerPush.mockReset();
  toastError.mockReset();
  useAuthStore.setState({ user: null, isAuthenticated: false });

  const docGoc = Storage.prototype.getItem;
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(function (this: Storage, key: string) {
    if (key === LOGIN_EPOCH_KEY && chan.nemMotLan) {
      chan.nemMotLan = false;
      throw new DOMException("bộ nhớ bị chặn", "SecurityError");
    }
    if (key === LOGIN_EPOCH_KEY && chan.nem) throw new DOMException("bộ nhớ bị chặn", "SecurityError");
    return docGoc.call(this, key);
  });

  maBoChanPhu = api.interceptors.response.use(undefined, (e: unknown) => {
    boChanPhu.cu.push(isStaleSessionRequestError(e));
    if (boChanPhu.viec === "chan-doc") chan.nem = true;
    else ghiKyNguyen("B", 9);
    return Promise.reject(e);
  });
  adapterGoc = api.defaults.adapter;
});

afterEach(() => {
  api.interceptors.response.eject(maBoChanPhu);
  api.defaults.adapter = adapterGoc;
  chan.nem = false;
  goLai();
});

describe("409 đổi mật khẩu qua bộ chặn thật — từng vế kết luận 'phiên cũ'", () => {
  it("H4-a: bộ chặn kết luận cũ, onError không đọc được kỷ nguyên ⇒ clearClientAuthState 0 lần, chỉ toast 'không hoàn tất'", async () => {
    boChanPhu.viec = "chan-doc";
    const { adapter } = taoAdapterGia(() => {
      ghiKyNguyen("B", 9);
      return { status: 409, data: { detail: CAU_409 } };
    });
    api.defaults.adapter = adapter;
    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper() });

    act(() => result.current.changePassword(duLieu));

    await waitFor(() => expect(toastError).toHaveBeenCalledTimes(1));
    expect(boChanPhu.cu).toEqual([true]);
    expect(toastError).toHaveBeenCalledWith(CAU_KHONG_HOAN_TAT);
    expect(demDon.n).toBe(0);
  });

  it("H4-b: cùng dựng ⇒ location.assign 0 lần, router.push 0 lần", async () => {
    boChanPhu.viec = "chan-doc";
    const { adapter } = taoAdapterGia(() => {
      ghiKyNguyen("B", 9);
      return { status: 409, data: { detail: CAU_409 } };
    });
    api.defaults.adapter = adapter;
    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper() });

    act(() => result.current.changePassword(duLieu));

    await waitFor(() => expect(toastError).toHaveBeenCalledTimes(1));
    expect(routerPush).not.toHaveBeenCalled();
    expect(nhatKy.filter((l) => l.kieu === "assign")).toEqual([]);
  });

  it("H5: onMutate không đọc được kỷ nguyên, bộ chặn thấy 'mới', phiên đổi SAU bộ chặn ⇒ chỉ toast, clearClientAuthState 0 lần", async () => {
    boChanPhu.viec = "ghi-B";
    const { adapter } = taoAdapterGia(() => ({ status: 409, data: { detail: CAU_409 } }));
    api.defaults.adapter = adapter;
    const { result } = renderHook(() => useAuth(), { wrapper: taoWrapper() });

    chan.nemMotLan = true; // đúng lần đọc kế tiếp: dấu của `onMutate`
    act(() => result.current.changePassword(duLieu));

    await waitFor(() => expect(toastError).toHaveBeenCalledTimes(1));
    expect(boChanPhu.cu).toEqual([false]);
    expect(toastError).toHaveBeenCalledWith(CAU_KHONG_HOAN_TAT);
    expect(demDon.n).toBe(0);
  });
});
