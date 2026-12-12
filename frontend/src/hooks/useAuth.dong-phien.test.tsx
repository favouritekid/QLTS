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
 *
 * Lượt 4 (T5 — owner 12-12-2026, Codex rà phần chênh lần 8 Q-4): nguồn ghi độc lập thứ hai — phản hồi CẬP NHẬT HỒ SƠ của
 * A về muộn (`updateProfileMutation.onSuccess` ⇒ `setUser`). Dấu phiên chụp lúc gửi (`onMutate`); phản hồi chỉ được ghi khi
 * dấu ấy còn là phiên hiện tại và cờ chặn tắt.
 *  T5a  phiên của tab đã đóng trong lúc chờ phản hồi ⇒ `auth-storage` KHÔNG mang A;
 *  T5b  tab khác đã đăng nhập B (ghi `auth-storage` B + kỷ nguyên B) trong lúc chờ ⇒ B KHÔNG bị A đè.
 * Biến thể phá dự kiến: bỏ phép kiểm phiên trong `onSuccess` ⇒ T5a + T5b ĐỎ.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

const apiGet = vi.hoisted(() => vi.fn());
const apiPost = vi.hoisted(() => vi.fn());
const apiPut = vi.hoisted(() => vi.fn());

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
    put: (...args: unknown[]) => apiPut(...args),
  },
  setApiLoggedOut: () => undefined,
  isApiLoggedOut: () => false,
}));

import { isApiLoggedOut, readLoginEpoch, setApiLoggedOut, writeNewLoginEpoch } from "@/lib/api/session-flags";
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

describe("useAuth — phản hồi cập nhật hồ sơ của phiên cũ về muộn không ghi lại auth-storage (T5)", () => {
  /** A sau khi đổi tên — đúng thứ máy chủ trả cho lần cập nhật hồ sơ của A. */
  const NGUOI_A_DA_SUA = { ...NGUOI_A, full_name: "A đã sửa" } as unknown as User;
  const NGUOI_B = {
    id: 99,
    username: "officer99",
    role: "officer",
    password_reset_required: false,
  } as unknown as User;

  /** Phản hồi PUT mà ca tự quyết lúc nào về. */
  function treoPut() {
    let tra!: (value: { data: User }) => void;
    apiPut.mockImplementation(() => new Promise<{ data: User }>((r) => (tra = r)));
    return { tra: (value: { data: User }) => tra(value) };
  }

  /** Gửi cập nhật hồ sơ; trả promise của lần gửi (không ném — ca đọc kết quả qua store / `auth-storage`). */
  async function guiCapNhat(updateProfileAsync: (data: { full_name: string }) => Promise<User>) {
    let gui!: Promise<unknown>;
    console.log("DIAG-T5 truoc buoc 1: await act(async () => {");
    await act(async () => {
      console.log("DIAG-T5 truoc buoc 2: gui = updateProfileAsync({ full_name: 'A đã sửa' }).catch((e");
      gui = updateProfileAsync({ full_name: "A đã sửa" }).catch((error: unknown) => error);
      console.log("DIAG-T5 truoc buoc 3: await Promise.resolve();");
      await Promise.resolve();
    });
    console.log("DIAG-T5 truoc buoc 4: await vi.waitFor(() => expect(apiPut, 'tiền đề: yêu cầu cập ");
    await vi.waitFor(() => expect(apiPut, "tiền đề: yêu cầu cập nhật hồ sơ đã gửi").toHaveBeenCalledTimes(1));
    console.log("DIAG-T5 truoc buoc 5: return gui;");
    return gui;
  }

  it("T5a: phiên của tab ĐÃ ĐÓNG trong lúc chờ phản hồi ⇒ phản hồi của A KHÔNG ghi A vào auth-storage", async () => {
    writeNewLoginEpoch(25);
    const put = treoPut();
    console.log("DIAG-T5 truoc buoc 6: const { result } = renderHook(() => useAuth({ initialData: N");
    const { result } = renderHook(() => useAuth({ initialData: NGUOI_A }), { wrapper: taoWrapper() });
    console.log("DIAG-T5 truoc buoc 7: const gui = await guiCapNhat(result.current.updateProfileAsy");
    const gui = await guiCapNhat(result.current.updateProfileAsync);

    console.log("DIAG-T5 truoc buoc 8: act(() => {");
    act(() => {
      clearClientAuthState();
    });
    console.log("DIAG-T5 truoc buoc 9: expect(nguoiTrongAuthStorage(), 'tiền đề: bước dọn đã xoá A ");
    expect(nguoiTrongAuthStorage(), "tiền đề: bước dọn đã xoá A khỏi auth-storage").toBeNull();

    console.log("DIAG-T5 truoc buoc 10: await act(async () => {");
    await act(async () => {
      console.log("DIAG-T5 truoc buoc 11: put.tra({ data: NGUOI_A_DA_SUA });");
      put.tra({ data: NGUOI_A_DA_SUA });
      console.log("DIAG-T5 truoc buoc 12: await gui;");
      await gui;
    });

    console.log("DIAG-T5 truoc buoc 13: expect(nguoiTrongAuthStorage()).toBeNull();");
    expect(nguoiTrongAuthStorage()).toBeNull();
  });

  it("T5b: tab khác đã đăng nhập B trong lúc chờ phản hồi ⇒ phản hồi của A KHÔNG đè B trong auth-storage", async () => {
    writeNewLoginEpoch(25);
    const put = treoPut();
    console.log("DIAG-T5 truoc buoc 14: const { result } = renderHook(() => useAuth({ initialData: N");
    const { result } = renderHook(() => useAuth({ initialData: NGUOI_A }), { wrapper: taoWrapper() });
    console.log("DIAG-T5 truoc buoc 15: const gui = await guiCapNhat(result.current.updateProfileAsy");
    const gui = await guiCapNhat(result.current.updateProfileAsync);
    // Lần làm mới `/users/me` sau phản hồi treo lại — chỉ đo đúng lần ghi của phản hồi cập nhật hồ sơ.
    apiGet.mockImplementation(() => new Promise(() => undefined));

    // Tab B: đăng nhập xong ⇒ kỷ nguyên B + `auth-storage` mang B (tab này chưa xử lý sự kiện `storage`).
    const kyNguyenB = writeNewLoginEpoch(NGUOI_B.id);
    window.localStorage.setItem("auth-storage", JSON.stringify({ state: { user: NGUOI_B }, version: 1 }));
    console.log("DIAG-T5 truoc buoc 16: expect(readLoginEpoch(), 'tiền đề: kỷ nguyên hiện tại là của");
    expect(readLoginEpoch(), "tiền đề: kỷ nguyên hiện tại là của B").toBe(kyNguyenB);
    console.log("DIAG-T5 truoc buoc 17: expect(isApiLoggedOut(), 'tiền đề: tab này chưa bị chặn requ");
    expect(isApiLoggedOut(), "tiền đề: tab này chưa bị chặn request").toBe(false);

    console.log("DIAG-T5 truoc buoc 18: await act(async () => {");
    await act(async () => {
      console.log("DIAG-T5 truoc buoc 19: put.tra({ data: NGUOI_A_DA_SUA });");
      put.tra({ data: NGUOI_A_DA_SUA });
      console.log("DIAG-T5 truoc buoc 20: await gui;");
      await gui;
    });

    console.log("DIAG-T5 truoc buoc 21: expect((nguoiTrongAuthStorage() as { id?: number } | null)?.");
    expect((nguoiTrongAuthStorage() as { id?: number } | null)?.id).toBe(NGUOI_B.id);
  });
});
