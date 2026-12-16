// @vitest-environment jsdom
/**
 * Việc 1 lượt 2, bước 7 (I19 / Đ2 / W3.4) — trang làm mới ở chế độ `csrf=1`.
 *
 * Hộp thoại đăng xuất nhánh 403 `CSRF_*` đưa người dùng tới `/session-refresh?redirect=…&csrf=1`. Chế độ này chỉ quay lại trang
 * đích khi có mã chống giả mạo MỚI (cookie `csrf_token` khác lúc bắt đầu) VÀ chứng minh được vẫn là phiên lúc tới trang
 * (`provesSameSession`). Thứ tự quyết định (W3.4): (A) cờ chặn bật ⇒ thôi; (B) không chứng minh cùng phiên ⇒ trang kiểm phiên;
 * (C) lỗi làm mới ⇒ như hôm nay; (D) không có mã mới ⇒ màn "Chưa làm mới được phiên đăng nhập"; còn lại ⇒ về đích.
 *
 * Đường thật: `refreshAccessToken` + nhật ký trên IndexedDB giả + `axios.defaults.adapter` giả (POST làm mới và
 * `fetchSessionUserDirect` dùng axios toàn cục). Chỉ `next/navigation` và `location` là giả.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import axios from "axios";

const thamSo = vi.hoisted(() => ({ q: new URLSearchParams() }));

vi.mock("next/navigation", () => ({
  useSearchParams: () => thamSo.q,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/session-refresh",
}));

import { acquireRefreshLock } from "@/lib/api/refresh-coordination/lock";
import { installFakeIdb, removeWebLocks } from "@/lib/api/refresh-coordination/test-harness";
import { subscribeRefreshCompleted } from "@/lib/api/refresh-completion";
import { LOGIN_EPOCH_KEY, setApiLoggedOut } from "@/lib/api/session-flags";
import { parseSr, withSr } from "@/lib/auth/sr-marker";
import { useAuthStore } from "@/lib/stores/auth.store";
import {
  KHOA_DAU_NGUOI_HIEN,
  caiLocationGia,
  cacLan,
  datCookieCsrf,
  demRequest,
  ghiKyNguyen,
  hoan,
  nguoiMau,
  taoAdapterGia,
  xoaCookieCsrf,
  type LanDieuHuong,
  type PhanHoiGia,
  type RequestDaNhan,
} from "@/test/phien-luot2";

import { SessionRefreshBootstrap } from "./SessionRefreshBootstrap";

const DICH = "/admissions";
const DICH_SR = withSr(DICH, parseSr(DICH) + 1);
const TRANG_KIEM_PHIEN = "/login?force_login=true";
const MAN_THAT_BAI = "Chưa làm mới được phiên đăng nhập";
const MA_MOI = "ma-moi-sau-lam-moi-0123456789";

let nhatKy: LanDieuHuong[];
let goLai: () => void;
let daNhan: RequestDaNhan[];
let adapterGoc: typeof axios.defaults.adapter;
/** Trả lời cho POST `/auth/refresh` (mặc định: đặt cookie mới, 200). */
let traLoiLamMoi: () => PhanHoiGia | Promise<PhanHoiGia>;
/** id người `/users/me` trả (đường `fetchSessionUserDirect`). */
let idMe: number;

const soPostLamMoi = () => demRequest(daNhan, "post", "/auth/refresh");
const soGetMe = () => demRequest(daNhan, "get", "/users/me");

/** Nhật ký có một lần làm mới đã xong (`resultKind`) ở thời điểm `now`. */
async function nhatKyDaXong(generationBefore: string | null, now = Date.now()) {
  const a = await acquireRefreshLock(generationBefore, now);
  if (a.status !== "acquired") throw new Error("không dựng được nhật ký");
  await a.handle.update({ phase: "in-flight" });
  await a.handle.update({ resultKind: "success" });
  await a.handle.release();
}

function lamMoiThanhCong(): PhanHoiGia {
  datCookieCsrf(MA_MOI);
  return { status: 200, data: {} };
}

beforeEach(() => {
  ({ nhatKy, goLai } = caiLocationGia("http://localhost/session-refresh?redirect=%2Fadmissions&csrf=1"));
  thamSo.q = new URLSearchParams({ redirect: DICH, csrf: "1" });
  window.localStorage.clear();
  window.sessionStorage.clear();
  xoaCookieCsrf();
  installFakeIdb();
  removeWebLocks();
  setApiLoggedOut(false);
  ghiKyNguyen("A", 7);
  useAuthStore.setState({ user: null, isAuthenticated: false });
  traLoiLamMoi = lamMoiThanhCong;
  idMe = 7;

  const gia = taoAdapterGia((config) => {
    const url = config.url ?? "";
    if (url.endsWith("/auth/refresh")) return traLoiLamMoi();
    if (url.endsWith("/users/me")) return { status: 200, data: nguoiMau(idMe) };
    return { status: 404, data: {} };
  });
  daNhan = gia.daNhan;
  adapterGoc = axios.defaults.adapter;
  axios.defaults.adapter = gia.adapter;
});

afterEach(() => {
  axios.defaults.adapter = adapterGoc;
  xoaCookieCsrf();
  vi.useRealTimers();
  goLai();
});

describe("csrf=1 — chỉ về đích khi có mã MỚI", () => {
  it("LO9-f: nhật ký 'success' tươi cùng kỷ nguyên, cookie vắng ⇒ 0 POST làm mới; không về đích; màn thất bại", async () => {
    await nhatKyDaXong("gen-truoc", Date.now() - 5_000);

    render(<SessionRefreshBootstrap />);

    expect(await screen.findByText(MAN_THAT_BAI)).toBeInTheDocument();
    expect(soPostLamMoi()).toBe(0);
    expect(cacLan(nhatKy, "replace")).not.toContain(DICH_SR);
  });

  it("LO9-g: nhật ký rỗng, cookie vắng; làm mới đặt cookie mới ⇒ replace(đích + _sr) đúng 1 lần", async () => {
    render(<SessionRefreshBootstrap />);

    await waitFor(() => expect(cacLan(nhatKy, "replace")).toEqual([DICH_SR]));
    expect(soPostLamMoi()).toBe(1);
  });

  it("LO9-i: cookie còn giá trị cũ X, nhật ký 'success' tươi ⇒ 0 POST; màn thất bại (đòi mã MỚI, không chỉ 'có')", async () => {
    datCookieCsrf("ma-cu-X-0123456789abcdef");
    await nhatKyDaXong("gen-truoc", Date.now() - 5_000);

    render(<SessionRefreshBootstrap />);

    expect(await screen.findByText(MAN_THAT_BAI)).toBeInTheDocument();
    expect(soPostLamMoi()).toBe(0);
  });

  it("LO9-j: sau LO9-f, 31 giây sau bấm 'Thử lại' ⇒ đúng 1 POST làm mới; cookie mới ⇒ về đích", async () => {
    const T0 = Date.now();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(T0);
    await nhatKyDaXong("gen-truoc", T0 - 5_000);
    render(<SessionRefreshBootstrap />);
    await screen.findByText(MAN_THAT_BAI);
    expect(soPostLamMoi()).toBe(0);

    vi.setSystemTime(T0 + 31_000);
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));

    await waitFor(() => expect(cacLan(nhatKy, "replace")).toEqual([DICH_SR]));
    expect(soPostLamMoi()).toBe(1);
  });
});

describe("csrf=1 — không về đích khi phiên đổi trong lúc làm mới", () => {
  it("LO9-h: kỷ nguyên B ghi trong lúc POST bay, /users/me KHỚP ⇒ 1 GET /users/me; replace đúng 1 lần tới trang kiểm phiên", async () => {
    const giu = hoan<void>();
    traLoiLamMoi = async () => {
      await giu.p;
      return lamMoiThanhCong();
    };
    render(<SessionRefreshBootstrap />);
    await waitFor(() => expect(soPostLamMoi()).toBe(1));

    ghiKyNguyen("B", 7);
    giu.giai();

    await waitFor(() => expect(cacLan(nhatKy, "replace")).toHaveLength(1));
    expect(cacLan(nhatKy, "replace")).toEqual([TRANG_KIEM_PHIEN]);
    expect(soGetMe()).toBe(1);
    expect(screen.queryByText(MAN_THAT_BAI)).not.toBeInTheDocument();
  });

  it("LO9-k: như LO9-h nhưng /users/me LỆCH (id 9) ⇒ location.href gán đúng 1 lần (session_mismatch); replace 0 lần", async () => {
    idMe = 9;
    const giu = hoan<void>();
    traLoiLamMoi = async () => {
      await giu.p;
      return lamMoiThanhCong();
    };
    render(<SessionRefreshBootstrap />);
    await waitFor(() => expect(soPostLamMoi()).toBe(1));

    ghiKyNguyen("B", 7);
    giu.giai();

    await waitFor(() => expect(cacLan(nhatKy, "href")).toHaveLength(1));
    expect(cacLan(nhatKy, "href")[0]).toContain("force_login=true");
    expect(cacLan(nhatKy, "href")[0]).toContain("reason=session_mismatch");
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(cacLan(nhatKy, "replace")).toEqual([]);
  });

  it("LO9-l: làm mới THÀNH CÔNG, kỷ nguyên đổi đúng lúc báo hoàn tất ⇒ replace tới trang kiểm phiên, không tới đích", async () => {
    const huy = subscribeRefreshCompleted(() => {
      ghiKyNguyen("B", 7);
    });
    try {
      render(<SessionRefreshBootstrap />);

      await waitFor(() => expect(cacLan(nhatKy, "replace")).toHaveLength(1));
      expect(cacLan(nhatKy, "replace")).toEqual([TRANG_KIEM_PHIEN]);
    } finally {
      huy();
    }
  });

  it("LO9-m: khoá kỷ nguyên bị xoá trong lúc POST bay ⇒ làm mới vẫn thành công; replace tới trang kiểm phiên (vị từ chặt)", async () => {
    const giu = hoan<void>();
    traLoiLamMoi = async () => {
      await giu.p;
      return lamMoiThanhCong();
    };
    render(<SessionRefreshBootstrap />);
    await waitFor(() => expect(soPostLamMoi()).toBe(1));

    window.localStorage.removeItem(LOGIN_EPOCH_KEY);
    giu.giai();

    await waitFor(() => expect(cacLan(nhatKy, "replace")).toHaveLength(1));
    expect(cacLan(nhatKy, "replace")).toEqual([TRANG_KIEM_PHIEN]);
  });
});

describe("csrf=1 — lối (B) ghi dấu người đang hiện (I16)", () => {
  it("SW23: tài liệu nạp với dấu '7', kho rỗng; dựng như LO9-h ⇒ lúc replace, dấu vẫn = '7' (không thành '?')", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    vi.resetModules();
    const { SessionRefreshBootstrap: TrangMoi } = await import("./SessionRefreshBootstrap");
    const flags = await import("@/lib/api/session-flags");
    flags.setApiLoggedOut(false);

    const giu = hoan<void>();
    traLoiLamMoi = async () => {
      await giu.p;
      return lamMoiThanhCong();
    };
    render(<TrangMoi />);
    await waitFor(() => expect(soPostLamMoi()).toBe(1));

    ghiKyNguyen("B", 7);
    giu.giai();

    await waitFor(() => expect(cacLan(nhatKy, "replace")).toHaveLength(1));
    expect(nhatKy.filter((l) => l.kieu === "replace")[0].dau).toBe("7");
  });

  it("SW23b: kho có người id 7, KHÔNG có dấu; dựng như LO9-h ⇒ lúc replace, dấu = '7' (lối (B) tự ghi)", async () => {
    useAuthStore.setState({ user: nguoiMau(7), isAuthenticated: true });
    const giu = hoan<void>();
    traLoiLamMoi = async () => {
      await giu.p;
      return lamMoiThanhCong();
    };
    render(<SessionRefreshBootstrap />);
    await waitFor(() => expect(soPostLamMoi()).toBe(1));

    ghiKyNguyen("B", 7);
    giu.giai();

    await waitFor(() => expect(cacLan(nhatKy, "replace")).toHaveLength(1));
    expect(nhatKy.filter((l) => l.kieu === "replace")[0].dau).toBe("7");
  });
});
