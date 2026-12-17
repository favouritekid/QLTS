// @vitest-environment jsdom
/**
 * Việc 1 lượt 2, bước 7 (I14 / I15 / Đ2 / W3) — đăng xuất CHƯA được máy chủ xác nhận.
 *
 * Trước: POST `/auth/logout` hỏng ⇒ rời trang tới `/login?force_login=true` (lớp đầu web xoá cookie). Lượt 1 bỏ việc xoá cookie
 * ở lớp đầu web ⇒ rời trang lúc ấy là để phiên sống trong khi người dùng tưởng đã thoát. Nay Ở LẠI và mở hộp thoại
 * "Chưa xác nhận được việc đăng xuất. Vui lòng thử lại." với MỘT nút "Thử lại".
 *
 * "Thử lại" chỉ gửi lại khi CHỨNG MINH được vẫn là phiên lúc bấm "Đăng xuất" (`provesSameSession`: cùng thế hệ tab, kỷ nguyên
 * đọc được, khác rỗng, bằng nhau). Không chứng minh được ⇒ sang trang kiểm phiên (`/login?force_login=true`), không gửi gì.
 * Nhánh 403 thiếu / sai mã chống giả mạo (`CSRF_*`) ⇒ "Thử lại" đi trang làm mới `?csrf=1` (lấy mã MỚI), không gửi lại ngay.
 *
 * Đường thật: `useAuth` + bộ chặn Axios thật (`lib/api/client.ts`) + adapter giả trên `api`. Chỉ `noteSessionTransition` được
 * thay bằng bản ghi (nhật ký IndexedDB có tệp test riêng: `useAuth.session-transition.test.tsx`).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { ReactNode } from "react";

const toastError = vi.hoisted(() => vi.fn());
const ghiChuyenPhien = vi.hoisted(() => ({ kinds: [] as string[] }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/admissions",
}));

vi.mock("sonner", () => ({
  toast: { error: toastError, success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

vi.mock("@/components/layouts/SecurityBanner", () => ({
  triggerBannerCheck: vi.fn(),
  triggerSuspiciousLoginBanner: vi.fn(),
  SecurityBanner: () => null,
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children?: ReactNode }) => <a href={href}>{children}</a>,
}));

vi.mock("@/lib/api/refresh", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/api/refresh")>();
  return {
    ...actual,
    noteSessionTransition: async (kind: string) => {
      ghiChuyenPhien.kinds.push(kind);
    },
  };
});

import { api } from "@/lib/api/client";
import { CSRF_HEADER_NAME } from "@/lib/api/csrf";
import { AUTH_ME_QUERY_KEY } from "@/lib/auth/session-user";
import { bumpAuthGeneration, LOGIN_EPOCH_KEY, setApiLoggedOut } from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";
import { LogoutNotConfirmedDialog } from "@/components/layouts/LogoutNotConfirmedDialog";
import { useLogoutRetry } from "@/lib/stores/logout-retry.store";
import {
  caiLocationGia,
  cacLan,
  choNhip,
  datCookieCsrf,
  demRequest,
  ghiKyNguyen,
  hoan,
  nguoiMau,
  taoAdapterGia,
  type LanDieuHuong,
  type PhanHoiGia,
  type RequestDaNhan,
} from "@/test/phien-luot2";

import { useAuth } from "./useAuth";

const CAU_HOP_THOAI = "Chưa xác nhận được việc đăng xuất. Vui lòng thử lại.";
const TRANG_KIEM_PHIEN = "/login?force_login=true";
const MA_CSRF = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6";

/** Công tắc chặn đọc kỷ nguyên (LO10-a/b/c). */
const chan = { nem: false };

let nhatKy: LanDieuHuong[];
let goLai: () => void;
let daNhan: RequestDaNhan[];
let adapterGoc: typeof api.defaults.adapter;
/** Trả lời cho từng lần POST `/auth/logout` theo thứ tự; hết danh sách ⇒ 204. */
let traLoiDangXuat: Array<() => PhanHoiGia | Promise<PhanHoiGia>>;
let qc: QueryClient;

function TrangGia() {
  const { logout } = useAuth();
  return (
    <>
      <button type="button" onClick={() => logout()}>
        Bấm đăng xuất
      </button>
      <LogoutNotConfirmedDialog />
    </>
  );
}

function dung() {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <TrangGia />
    </QueryClientProvider>,
  );
}

const soPostDangXuat = () => demRequest(daNhan, "post", "/auth/logout");

/** Bấm "Đăng xuất", chờ hộp thoại hiện (LO1 là ca khẳng định riêng của bước này). */
async function bamDangXuatRoiChoHopThoai() {
  fireEvent.click(screen.getByRole("button", { name: "Bấm đăng xuất" }));
  await screen.findByText(CAU_HOP_THOAI);
}

async function bamThuLai() {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    await choNhip();
  });
}

beforeEach(() => {
  ({ nhatKy, goLai } = caiLocationGia("http://localhost/admissions?tab=2"));
  window.localStorage.clear();
  window.sessionStorage.clear();
  setApiLoggedOut(false);
  ghiKyNguyen("A", 7);
  datCookieCsrf(MA_CSRF);
  chan.nem = false;
  ghiChuyenPhien.kinds = [];
  toastError.mockReset();
  traLoiDangXuat = [];
  useAuthStore.setState({ user: nguoiMau(7), isAuthenticated: true });
  useLogoutRetry.setState({ open: false });

  const docGoc = Storage.prototype.getItem;
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(function (this: Storage, key: string) {
    if (key === LOGIN_EPOCH_KEY && chan.nem) throw new DOMException("bộ nhớ bị chặn", "SecurityError");
    return docGoc.call(this, key);
  });

  const gia = taoAdapterGia((config) => {
    const url = config.url ?? "";
    if (url.endsWith("/users/me")) return { status: 200, data: nguoiMau(7) };
    if (url.endsWith("/auth/logout")) {
      const tiep = traLoiDangXuat.shift();
      return tiep ? tiep() : { status: 204 };
    }
    return { status: 404, data: {} };
  });
  daNhan = gia.daNhan;
  adapterGoc = api.defaults.adapter;
  api.defaults.adapter = gia.adapter;
});

afterEach(() => {
  api.defaults.adapter = adapterGoc;
  chan.nem = false;
  useLogoutRetry.setState({ open: false });
  goLai();
});

describe("Đăng xuất chưa được xác nhận — ở lại và cho thử lại (I14)", () => {
  it("LO1: lỗi mạng ⇒ location.href không đổi; hộp thoại có đúng câu owner", async () => {
    traLoiDangXuat = [() => ({ mang: true })];
    dung();

    fireEvent.click(screen.getByRole("button", { name: "Bấm đăng xuất" }));

    expect(await screen.findByText(CAU_HOP_THOAI)).toBeInTheDocument();
    expect(cacLan(nhatKy, "href")).toEqual([]);
  });

  it("LO2: sau LO1, bấm 'Thử lại' (cùng phiên) ⇒ đúng 1 POST lần hai kèm header chống giả mạo; 204 ⇒ /login", async () => {
    traLoiDangXuat = [() => ({ mang: true }), () => ({ status: 204 })];
    dung();
    await bamDangXuatRoiChoHopThoai();

    await bamThuLai();

    await waitFor(() => expect(cacLan(nhatKy, "href")).toEqual(["/login"]));
    expect(soPostDangXuat()).toBe(2);
    const lanHai = daNhan.filter((r) => r.method === "post" && r.url.endsWith("/auth/logout"))[1];
    expect(lanHai.config.headers?.[CSRF_HEADER_NAME]).toBe(MA_CSRF);
  });

  it("LO3: sau LO1, tab khác đăng nhập (kỷ nguyên mới) rồi bấm 'Thử lại' ⇒ KHÔNG POST lần hai; sang trang kiểm phiên", async () => {
    traLoiDangXuat = [() => ({ mang: true })];
    dung();
    await bamDangXuatRoiChoHopThoai();

    ghiKyNguyen("B", 9);
    await bamThuLai();

    await waitFor(() => expect(cacLan(nhatKy, "href")).toEqual([TRANG_KIEM_PHIEN]));
    expect(soPostDangXuat()).toBe(1);
  });

  it("LO8: hộp thoại mở, /users/me bị bộ chặn huỷ ⇒ không toast 'Không thể tải thông tin người dùng.'", async () => {
    traLoiDangXuat = [() => ({ mang: true })];
    dung();
    await bamDangXuatRoiChoHopThoai();

    await act(async () => {
      await qc.invalidateQueries({ queryKey: AUTH_ME_QUERY_KEY });
    });
    await waitFor(() => expect(qc.getQueryState(AUTH_ME_QUERY_KEY)?.status).toBe("error"), { timeout: 4000 });
    await act(async () => {
      await choNhip();
    });

    expect(toastError).not.toHaveBeenCalledWith("Không thể tải thông tin người dùng.");
  });
});

describe("Kết quả POST đăng xuất ⇒ loại chuyển phiên ghi nhật ký (I15)", () => {
  it("LO4: 2xx, dấu còn mới ⇒ noteSessionTransition('logout-success') và /login", async () => {
    traLoiDangXuat = [() => ({ status: 204 })];
    dung();

    fireEvent.click(screen.getByRole("button", { name: "Bấm đăng xuất" }));

    await waitFor(() => expect(cacLan(nhatKy, "href")).toEqual(["/login"]));
    expect(ghiChuyenPhien.kinds).toEqual(["logout-success"]);
  });

  it("LO5: 2xx về SAU khi kỷ nguyên đổi ⇒ 'logout-failed', sang trang kiểm phiên", async () => {
    const giu = hoan<void>();
    traLoiDangXuat = [
      async () => {
        await giu.p;
        return { status: 204 };
      },
    ];
    dung();

    fireEvent.click(screen.getByRole("button", { name: "Bấm đăng xuất" }));
    await waitFor(() => expect(soPostDangXuat()).toBe(1));
    ghiKyNguyen("B", 9);
    giu.giai();

    await waitFor(() => expect(cacLan(nhatKy, "href")).toEqual([TRANG_KIEM_PHIEN]));
    expect(ghiChuyenPhien.kinds).toEqual(["logout-failed"]);
  });

  it("LO6: 401 ⇒ 'logout-failed', /login trần", async () => {
    traLoiDangXuat = [() => ({ status: 401, data: { detail: "Not authenticated" } })];
    dung();

    fireEvent.click(screen.getByRole("button", { name: "Bấm đăng xuất" }));

    await waitFor(() => expect(cacLan(nhatKy, "href")).toEqual(["/login"]));
    expect(ghiChuyenPhien.kinds).toEqual(["logout-failed"]);
  });

  it("LO7: 500 ⇒ 'logout-failed', ở lại (hộp thoại mở)", async () => {
    traLoiDangXuat = [() => ({ status: 500, data: {} })];
    dung();

    fireEvent.click(screen.getByRole("button", { name: "Bấm đăng xuất" }));

    await screen.findByText(CAU_HOP_THOAI);
    expect(ghiChuyenPhien.kinds).toEqual(["logout-failed"]);
    expect(cacLan(nhatKy, "href")).toEqual([]);
  });
});

describe("403 thiếu / sai mã chống giả mạo — Thử lại qua trang làm mới (Đ2)", () => {
  it("LO9-a: 403 CSRF_TOKEN_MISSING ⇒ 'Thử lại' = location.assign đúng 1 lần tới /session-refresh (redirect = trang hiện tại, csrf=1); không POST lần hai", async () => {
    traLoiDangXuat = [() => ({ status: 403, data: { error_code: "CSRF_TOKEN_MISSING", detail: "CSRF token missing" } })];
    dung();
    await bamDangXuatRoiChoHopThoai();

    await bamThuLai();

    const assign = cacLan(nhatKy, "assign");
    expect(assign).toHaveLength(1);
    const dich = new URL(assign[0], "http://localhost");
    expect(dich.pathname).toBe("/session-refresh");
    expect(dich.searchParams.get("redirect")).toBe("/admissions?tab=2");
    expect(dich.searchParams.get("csrf")).toBe("1");
    expect(soPostDangXuat()).toBe(1);
  });

  it("LO9-b: 403 FORBIDDEN (không phải mã chống giả mạo) ⇒ 'Thử lại' GỬI LẠI POST, không assign", async () => {
    traLoiDangXuat = [() => ({ status: 403, data: { error_code: "FORBIDDEN", detail: "Forbidden" } }), () => ({ status: 204 })];
    dung();
    await bamDangXuatRoiChoHopThoai();

    await bamThuLai();

    await waitFor(() => expect(soPostDangXuat()).toBe(2));
    expect(cacLan(nhatKy, "assign")).toEqual([]);
  });

  it("LO9-c: 403 mã, tab khác đăng nhập trước khi bấm ⇒ trang kiểm phiên; không assign /session-refresh; không POST lần hai", async () => {
    traLoiDangXuat = [() => ({ status: 403, data: { error_code: "CSRF_TOKEN_INVALID", detail: "CSRF token invalid" } })];
    dung();
    await bamDangXuatRoiChoHopThoai();

    ghiKyNguyen("B", 9);
    await bamThuLai();

    await waitFor(() => expect(cacLan(nhatKy, "href")).toEqual([TRANG_KIEM_PHIEN]));
    expect(cacLan(nhatKy, "assign")).toEqual([]);
    expect(soPostDangXuat()).toBe(1);
  });

  it("LO9-d: sau LO9-a, tài liệu mới (nạp lại mô-đun, bộ nhớ giữ nguyên) + 60 giây ⇒ 0 POST /auth/logout", async () => {
    traLoiDangXuat = [() => ({ status: 403, data: { error_code: "CSRF_TOKEN_MISSING", detail: "CSRF token missing" } })];
    const { unmount } = dung();
    await bamDangXuatRoiChoHopThoai();
    await bamThuLai();
    expect(cacLan(nhatKy, "assign")).toHaveLength(1);
    unmount();

    // Tài liệu MỚI: mô-đun nạp lại, cờ chặn của tài liệu cũ không còn; localStorage / sessionStorage / cookie giữ nguyên.
    vi.resetModules();
    const flags = await import("@/lib/api/session-flags");
    flags.setApiLoggedOut(false);
    const moi = await import("@/lib/api/client");
    const ghiMoi = taoAdapterGia((config) =>
      (config.url ?? "").endsWith("/users/me") ? { status: 200, data: nguoiMau(7) } : { status: 204 },
    );
    const adapterGocMoi = moi.api.defaults.adapter;
    moi.api.defaults.adapter = ghiMoi.adapter;
    const { NavUser } = await import("@/components/layouts/dashboard/NavUser");
    const { LogoutNotConfirmedDialog: HopThoaiMoi } = await import("@/components/layouts/LogoutNotConfirmedDialog");
    const qcMoi = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    vi.useFakeTimers();
    try {
      render(
        <QueryClientProvider client={qcMoi}>
          <NavUser isCollapsed={false} />
          <HopThoaiMoi />
        </QueryClientProvider>,
      );
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60_000);
      });
    } finally {
      vi.useRealTimers();
      moi.api.defaults.adapter = adapterGocMoi;
    }

    expect(demRequest(ghiMoi.daNhan, "post", "/auth/logout")).toBe(0);
  });
});

describe("'Thử lại' chỉ gửi khi CHỨNG MINH cùng phiên (W3)", () => {
  it("LO10-a: lần đầu lỗi mạng; lúc bấm 'Thử lại' bộ nhớ ném ⇒ 0 POST lần hai; sang trang kiểm phiên", async () => {
    traLoiDangXuat = [() => ({ mang: true })];
    dung();
    await bamDangXuatRoiChoHopThoai();

    chan.nem = true;
    await bamThuLai();

    await waitFor(() => expect(cacLan(nhatKy, "href")).toEqual([TRANG_KIEM_PHIEN]));
    expect(soPostDangXuat()).toBe(1);
  });

  it("LO10-b: bộ nhớ ném từ trước lần bấm đầu tới hết ca; bấm 'Thử lại' hai lần ⇒ 0 POST lần hai", async () => {
    traLoiDangXuat = [() => ({ mang: true })];
    chan.nem = true;
    dung();
    await bamDangXuatRoiChoHopThoai();

    await bamThuLai();
    await bamThuLai();

    expect(soPostDangXuat()).toBe(1);
  });

  it("LO10-c: bộ nhớ ném lúc chụp dấu, đọc được lúc bấm ⇒ 0 POST lần hai", async () => {
    traLoiDangXuat = [() => ({ mang: true })];
    chan.nem = true;
    dung();
    await bamDangXuatRoiChoHopThoai();

    chan.nem = false;
    await bamThuLai();

    await waitFor(() => expect(cacLan(nhatKy, "href")).toEqual([TRANG_KIEM_PHIEN]));
    expect(soPostDangXuat()).toBe(1);
  });

  it("LO10-d: kỷ nguyên A lúc bấm Đăng xuất, bị XOÁ trước 'Thử lại' ⇒ 0 POST lần hai; trang kiểm phiên đúng 1 lần", async () => {
    traLoiDangXuat = [() => ({ mang: true })];
    dung();
    await bamDangXuatRoiChoHopThoai();

    window.localStorage.removeItem(LOGIN_EPOCH_KEY);
    await bamThuLai();

    await waitFor(() => expect(cacLan(nhatKy, "href")).toHaveLength(1));
    expect(cacLan(nhatKy, "href")).toEqual([TRANG_KIEM_PHIEN]);
    expect(soPostDangXuat()).toBe(1);
  });

  it("LO10-e: kỷ nguyên A cả hai lúc, thế hệ tab tăng trước 'Thử lại' ⇒ 0 POST lần hai; trang kiểm phiên", async () => {
    traLoiDangXuat = [() => ({ mang: true })];
    dung();
    await bamDangXuatRoiChoHopThoai();

    bumpAuthGeneration();
    await bamThuLai();

    await waitFor(() => expect(cacLan(nhatKy, "href")).toEqual([TRANG_KIEM_PHIEN]));
    expect(soPostDangXuat()).toBe(1);
  });

  it("LO10-f: không có khoá kỷ nguyên ngay từ lúc bấm Đăng xuất (rỗng cả hai lúc) ⇒ 0 POST lần hai", async () => {
    window.localStorage.removeItem(LOGIN_EPOCH_KEY);
    traLoiDangXuat = [() => ({ mang: true })];
    dung();
    await bamDangXuatRoiChoHopThoai();

    await bamThuLai();

    await waitFor(() => expect(cacLan(nhatKy, "href")).toEqual([TRANG_KIEM_PHIEN]));
    expect(soPostDangXuat()).toBe(1);
  });

  it("LO10-g: nhánh 403 mã, khoá kỷ nguyên bị xoá trước 'Thử lại' ⇒ KHÔNG assign /session-refresh; trang kiểm phiên", async () => {
    traLoiDangXuat = [() => ({ status: 403, data: { error_code: "CSRF_TOKEN_INVALID", detail: "CSRF token invalid" } })];
    dung();
    await bamDangXuatRoiChoHopThoai();

    window.localStorage.removeItem(LOGIN_EPOCH_KEY);
    await bamThuLai();

    await waitFor(() => expect(cacLan(nhatKy, "href")).toEqual([TRANG_KIEM_PHIEN]));
    expect(cacLan(nhatKy, "assign").filter((u) => u.startsWith("/session-refresh"))).toEqual([]);
  });
});

describe("Nối dây", () => {
  it("layout dashboard dựng LogoutNotConfirmedDialog (hộp thoại sống ở mọi trang đã đăng nhập)", () => {
    const layout = readFileSync(resolve(__dirname, "../app/(dashboard)/layout.tsx"), "utf-8");
    expect(layout).toMatch(/<LogoutNotConfirmedDialog\s*\/>/);
  });
});
