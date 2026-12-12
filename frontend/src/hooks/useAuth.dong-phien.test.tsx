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
 *
 * Lượt 4b (sửa cách dựng ca): CI của `1923e7ad` báo T5a, T5b "Test timed out in 10000ms". Nguyên nhân ở trợ giúp gửi:
 * hàm `async` `return` THẲNG promise còn treo của lần gửi ⇒ promise của chính hàm NHẬN THEO promise ấy ⇒ `await` lời gọi
 * chờ tới lúc phản hồi về, mà phản hồi chỉ được trả ở dòng SAU lời `await` ⇒ không bao giờ tới. Nay trợ giúp trả `{ xong }`
 * (đối tượng không phải thenable). Lời khẳng định của T5a, T5b giữ nguyên.
 *
 * Lượt 4b (K2 — vẫn tiêu chí T5: "Phản hồi của A không được ghi A trở lại auth-storage sau khi phiên đã đóng hoặc B đã đăng
 * nhập"): effect đồng bộ chép bộ đệm `/users/me` vào store mỗi khi bộ đệm hoặc store đổi; cổng F (cờ chặn) không thấy lần
 * đăng nhập B ở tab khác khi tab này CHƯA xử lý sự kiện `storage`. Mỗi bản người dùng vào bộ đệm mang dấu phiên lúc GỬI
 * (`lib/auth/session-user-stamp.ts`); effect chỉ chép bản có dấu còn hiện hành.
 *  K2-me-muon        phản hồi `/users/me` của A về SAU khi kỷ nguyên B đã ghi ⇒ `auth-storage` vẫn B;
 *  K2-me-doi-chung   phản hồi `/users/me` bình thường ⇒ vẫn chép vào `auth-storage`;
 *  K2-admin-muon     admin sửa CHÍNH mình (`useAdminUpdateUser` ghi thẳng bộ đệm), phản hồi về SAU khi B đăng nhập ⇒ vẫn B;
 *  K2-admin-doi-chung  như trên, không ai đăng nhập khác ⇒ vẫn chép;
 *  K2-ssr-doi-chung  bản máy chủ dựng sẵn (`initialData`) khác store ⇒ vẫn chép ngay lần vẽ đầu.
 * Biến thể phá dự kiến (tệp dự đoán lượt 4b): bỏ vế dấu ở effect ⇒ K2-me-muon + K2-admin-muon ĐỎ; bỏ bước chuyển dấu khi
 * chia sẻ cấu trúc ⇒ hai ca đối chứng `/users/me` + admin ĐỎ; admin đóng dấu lúc NHẬN ⇒ K2-admin-muon ĐỎ; bỏ dấu của
 * `initialData` ⇒ K2-ssr-doi-chung ĐỎ.
 *
 * Lượt 5 (T5 — owner 12-12-2026): "Dữ liệu hồ sơ do máy chủ lấy cho A chỉ được ghi vào auth-storage khi còn chứng minh được
 * nó thuộc phiên hiện tại. Ca cần bắt là B đăng nhập trước lần render đầu tiên của dữ liệu A."
 *  V4-ssr-B-truoc-lan-ve-dau  tab khác đăng nhập B TRƯỚC lần vẽ đầu của bản máy chủ dựng cho A ⇒ `auth-storage` vẫn B;
 *  V4-ssr-cung-phien          (đối chứng) không ai đăng nhập khác ⇒ bản dựng sẵn vẫn chép ngay lần vẽ đầu.
 * Cả hai treo mọi lần làm mới `/users/me` — lối ghi duy nhất được đo là bản dựng sẵn.
 * Biến thể phá dự kiến: bỏ phép chứng minh nguồn (đóng dấu bản dựng sẵn bằng phiên lúc vẽ, như lượt 4b) ⇒
 * V4-ssr-B-truoc-lan-ve-dau ĐỎ.
 */
import { describe, it, expect, vi, beforeEach, afterEach, type Mock } from "vitest";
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
import { AUTH_ME_QUERY_KEY } from "@/lib/auth/session-user";
import { useAuthStore } from "@/lib/stores/auth.store";
import type { User } from "@/types/api.types";

import { useAdminUpdateUser } from "./useAdminUsers";
import { useAuth } from "./useAuth";

const NGUOI_A = {
  id: 25,
  username: "officer1",
  role: "officer",
  password_reset_required: false,
} as unknown as User;

const NGUOI_B = {
  id: 99,
  username: "officer99",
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
function taoBoDem() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  }
  return { queryClient, wrapper: Wrapper };
}

function taoWrapper() {
  return taoBoDem().wrapper;
}

/** Phản hồi mà ca tự quyết lúc nào về, cho một lớp mạng giả (`apiGet` / `apiPut`). */
function treo(mangGia: Mock) {
  let tra!: (value: { data: User }) => void;
  mangGia.mockImplementation(() => new Promise<{ data: User }>((r) => (tra = r)));
  return { tra: (value: { data: User }) => tra(value) };
}

/**
 * Gửi một yêu cầu rồi chờ tới lúc nó THẬT SỰ đi (lớp mạng giả đã được gọi). Trả `{ xong }` — promise của lần gửi (không ném;
 * ca đọc kết quả qua store / `auth-storage`) BỌC trong một đối tượng. KHÔNG `return` thẳng promise ấy: hàm `async` trả một
 * promise còn treo thì promise của chính nó nhận theo promise ấy ⇒ `await` lời gọi chờ tới lúc phản hồi về, mà phản hồi chỉ
 * được trả SAU lời `await` ⇒ ca treo tới hết giờ (đúng lỗi T5a, T5b lượt 4).
 */
async function guiVaChoDi(
  gui: () => Promise<unknown>,
  mangGia: Mock,
  tenYeuCau: string,
): Promise<{ xong: Promise<unknown> }> {
  let xong!: Promise<unknown>;
  await act(async () => {
    xong = gui().catch((error: unknown) => error);
    await Promise.resolve();
  });
  await vi.waitFor(() => expect(mangGia, `tiền đề: ${tenYeuCau} đã gửi`).toHaveBeenCalledTimes(1));
  return { xong };
}

/** Tab B: đăng nhập xong ⇒ kỷ nguyên B + `auth-storage` mang B (tab này CHƯA xử lý sự kiện `storage`). */
function tabKhacDangNhapB() {
  const kyNguyenB = writeNewLoginEpoch(NGUOI_B.id);
  window.localStorage.setItem("auth-storage", JSON.stringify({ state: { user: NGUOI_B }, version: 1 }));
  expect(readLoginEpoch(), "tiền đề: kỷ nguyên hiện tại là của B").toBe(kyNguyenB);
  expect(isApiLoggedOut(), "tiền đề: tab này chưa bị chặn request (cổng cờ không chặn)").toBe(false);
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

  /** Gửi cập nhật hồ sơ (qua `guiVaChoDi` — trả `{ xong }`, không treo). */
  function guiCapNhat(updateProfileAsync: (data: { full_name: string }) => Promise<User>) {
    return guiVaChoDi(() => updateProfileAsync({ full_name: "A đã sửa" }), apiPut, "yêu cầu cập nhật hồ sơ");
  }

  it("T5a: phiên của tab ĐÃ ĐÓNG trong lúc chờ phản hồi ⇒ phản hồi của A KHÔNG ghi A vào auth-storage", async () => {
    writeNewLoginEpoch(25);
    const put = treo(apiPut);
    const { result } = renderHook(() => useAuth({ initialData: NGUOI_A }), { wrapper: taoWrapper() });
    const { xong } = await guiCapNhat(result.current.updateProfileAsync);

    act(() => {
      clearClientAuthState();
    });
    expect(nguoiTrongAuthStorage(), "tiền đề: bước dọn đã xoá A khỏi auth-storage").toBeNull();

    await act(async () => {
      put.tra({ data: NGUOI_A_DA_SUA });
      await xong;
    });

    expect(nguoiTrongAuthStorage()).toBeNull();
  });

  it("T5b: tab khác đã đăng nhập B trong lúc chờ phản hồi ⇒ phản hồi của A KHÔNG đè B trong auth-storage", async () => {
    writeNewLoginEpoch(25);
    const put = treo(apiPut);
    const { result } = renderHook(() => useAuth({ initialData: NGUOI_A }), { wrapper: taoWrapper() });
    const { xong } = await guiCapNhat(result.current.updateProfileAsync);
    // Lần làm mới `/users/me` sau phản hồi treo lại — chỉ đo đúng lần ghi của phản hồi cập nhật hồ sơ.
    apiGet.mockImplementation(() => new Promise(() => undefined));

    tabKhacDangNhapB();

    await act(async () => {
      put.tra({ data: NGUOI_A_DA_SUA });
      await xong;
    });

    expect((nguoiTrongAuthStorage() as { id?: number } | null)?.id).toBe(NGUOI_B.id);
  });
});

describe("useAuth — bộ đệm /users/me chỉ được chép vào auth-storage khi dấu phiên lúc gửi còn hiện hành (K2, T5)", () => {
  /** A theo máy chủ ở lần làm mới — KHÁC bản đang trong bộ đệm ⇒ React Query ghép một bản MỚI (chia sẻ cấu trúc). */
  const NGUOI_A_MOI = { ...NGUOI_A, full_name: "A theo máy chủ" } as unknown as User;
  /** A sau khi admin sửa ở màn Quản trị người dùng. */
  const NGUOI_A_ADMIN_SUA = { ...NGUOI_A, full_name: "A do admin sửa" } as unknown as User;

  /** Làm mới `/users/me` (như khi một màn hình gọi `invalidateQueries`, hoặc cửa sổ được focus lại) — chờ tới lúc đã gửi. */
  async function lamMoiMe(queryClient: QueryClient) {
    await act(async () => {
      void queryClient.invalidateQueries({ queryKey: AUTH_ME_QUERY_KEY });
      await Promise.resolve();
    });
    await vi.waitFor(() => expect(apiGet, "tiền đề: yêu cầu /users/me đã gửi").toHaveBeenCalledTimes(1));
  }

  it("K2-me-muon: phản hồi /users/me của A về SAU khi tab khác đã đăng nhập B (tab này chưa xử lý storage) ⇒ A KHÔNG đè B trong auth-storage", async () => {
    writeNewLoginEpoch(NGUOI_A.id);
    const { queryClient, wrapper } = taoBoDem();
    const { result } = renderHook(() => useAuth({ initialData: NGUOI_A }), { wrapper });
    const me = treo(apiGet);
    await lamMoiMe(queryClient);

    tabKhacDangNhapB();

    await act(async () => {
      me.tra({ data: NGUOI_A_MOI });
    });
    await vi.waitFor(() =>
      expect(result.current.user?.full_name, "tiền đề: phản hồi của A đã vào bộ đệm /users/me").toBe("A theo máy chủ"),
    );

    expect((nguoiTrongAuthStorage() as { id?: number } | null)?.id).toBe(NGUOI_B.id);
  });

  it("K2-me-doi-chung: phản hồi /users/me bình thường (không ai đăng nhập khác) ⇒ vẫn chép vào auth-storage", async () => {
    writeNewLoginEpoch(NGUOI_A.id);
    const { queryClient, wrapper } = taoBoDem();
    const { result } = renderHook(() => useAuth({ initialData: NGUOI_A }), { wrapper });
    const me = treo(apiGet);
    await lamMoiMe(queryClient);

    await act(async () => {
      me.tra({ data: NGUOI_A_MOI });
    });
    await vi.waitFor(() =>
      expect(result.current.user?.full_name, "tiền đề: phản hồi đã vào bộ đệm /users/me").toBe("A theo máy chủ"),
    );

    expect((nguoiTrongAuthStorage() as { full_name?: string } | null)?.full_name).toBe("A theo máy chủ");
  });

  it("K2-admin-muon: admin sửa CHÍNH mình, phản hồi về SAU khi tab khác đã đăng nhập B ⇒ A KHÔNG đè B trong auth-storage", async () => {
    writeNewLoginEpoch(NGUOI_A.id);
    const put = treo(apiPut);
    // Lối duy nhất vào bộ đệm ở ca này là `setQueryData` của màn quản trị — mọi lần làm mới `/users/me` treo lại.
    apiGet.mockImplementation(() => new Promise(() => undefined));
    const { result } = renderHook(
      () => ({ auth: useAuth({ initialData: NGUOI_A }), admin: useAdminUpdateUser(NGUOI_A.id) }),
      { wrapper: taoWrapper() },
    );
    const { xong } = await guiVaChoDi(
      () => result.current.admin.mutateAsync({ full_name: "A do admin sửa" }),
      apiPut,
      "yêu cầu sửa người dùng",
    );

    tabKhacDangNhapB();

    await act(async () => {
      put.tra({ data: NGUOI_A_ADMIN_SUA });
      await xong;
    });
    await vi.waitFor(() =>
      expect(result.current.auth.user?.full_name, "tiền đề: bản admin vừa sửa đã vào bộ đệm /users/me").toBe(
        "A do admin sửa",
      ),
    );

    expect((nguoiTrongAuthStorage() as { id?: number } | null)?.id).toBe(NGUOI_B.id);
  });

  it("K2-admin-doi-chung: admin sửa CHÍNH mình, không ai đăng nhập khác ⇒ bản vừa sửa vẫn chép vào auth-storage", async () => {
    writeNewLoginEpoch(NGUOI_A.id);
    const put = treo(apiPut);
    apiGet.mockImplementation(() => new Promise(() => undefined));
    const { result } = renderHook(
      () => ({ auth: useAuth({ initialData: NGUOI_A }), admin: useAdminUpdateUser(NGUOI_A.id) }),
      { wrapper: taoWrapper() },
    );
    const { xong } = await guiVaChoDi(
      () => result.current.admin.mutateAsync({ full_name: "A do admin sửa" }),
      apiPut,
      "yêu cầu sửa người dùng",
    );

    await act(async () => {
      put.tra({ data: NGUOI_A_ADMIN_SUA });
      await xong;
    });
    await vi.waitFor(() =>
      expect(result.current.auth.user?.full_name, "tiền đề: bản admin vừa sửa đã vào bộ đệm /users/me").toBe(
        "A do admin sửa",
      ),
    );

    expect((nguoiTrongAuthStorage() as { full_name?: string } | null)?.full_name).toBe("A do admin sửa");
  });

  it("V4-ssr-B-truoc-lan-ve-dau: tab khác đăng nhập B TRƯỚC lần vẽ đầu của bản máy chủ dựng cho A ⇒ A KHÔNG đè B trong auth-storage", () => {
    // Phiên A lúc máy chủ dựng trang (bản dựng sẵn lấy bằng cookie A).
    writeNewLoginEpoch(NGUOI_A.id);
    apiGet.mockImplementation(() => new Promise(() => undefined));
    const banMayChuDungChoA = { ...NGUOI_A, full_name: "A theo trang máy chủ dựng (V4)" } as unknown as User;

    // Trước khi trang của A kịp vẽ lần đầu: tab khác đăng nhập B (kỷ nguyên B + auth-storage B).
    tabKhacDangNhapB();
    renderHook(() => useAuth({ initialData: banMayChuDungChoA }), { wrapper: taoWrapper() });

    expect((nguoiTrongAuthStorage() as { id?: number } | null)?.id).toBe(NGUOI_B.id);
  });

  it("V4-ssr-cung-phien (đối chứng): không ai đăng nhập khác ⇒ bản máy chủ dựng cho A vẫn chép vào auth-storage ngay lần vẽ đầu", () => {
    writeNewLoginEpoch(NGUOI_A.id);
    apiGet.mockImplementation(() => new Promise(() => undefined));
    const banMayChuDungChoA = { ...NGUOI_A, full_name: "A theo trang máy chủ dựng (V4 đối chứng)" } as unknown as User;

    renderHook(() => useAuth({ initialData: banMayChuDungChoA }), { wrapper: taoWrapper() });

    expect((nguoiTrongAuthStorage() as { full_name?: string } | null)?.full_name).toBe(
      "A theo trang máy chủ dựng (V4 đối chứng)",
    );
  });

  it("K2-ssr-doi-chung: bản máy chủ dựng sẵn (initialData) khác store ⇒ vẫn chép vào auth-storage ngay lần vẽ đầu", () => {
    writeNewLoginEpoch(NGUOI_A.id);
    // Đối tượng MỚI cho riêng ca (dấu theo đối tượng — không dùng lại hằng của ca khác).
    const banMayChuDungSan = { ...NGUOI_A, full_name: "A theo trang máy chủ dựng" } as unknown as User;

    renderHook(() => useAuth({ initialData: banMayChuDungSan }), { wrapper: taoWrapper() });

    expect((nguoiTrongAuthStorage() as { full_name?: string } | null)?.full_name).toBe("A theo trang máy chủ dựng");
  });
});
