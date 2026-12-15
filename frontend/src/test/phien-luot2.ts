/**
 * Trợ giúp test — việc 1, lượt 2 giao diện (409 đổi mật khẩu, đăng xuất chưa xác nhận, chế độ chuyển phiên).
 *
 * Request đi qua ADAPTER Axios giả, không qua mạng: MSW chỉ chặn `fetch` / XHR nên tệp dùng trợ giúp này không cần máy chủ giả.
 * Hai chỗ đặt adapter, vì `axios.create` chép `defaults` lúc tạo: `api.defaults.adapter` cho mọi request của `api`, còn
 * `axios.defaults.adapter` cho `axios.post` / `axios.get` toàn cục (POST làm mới trong `refresh.ts`, `fetchSessionUserDirect`).
 *
 * Ghi nhận bằng mảng + hàm thường, KHÔNG `vi.fn`: cấu hình vitest bật `mockReset` / `restoreMocks` nên thân `vi.fn` bị xoá giữa ca.
 */
import { AxiosError, type AxiosAdapter, type AxiosResponse, type InternalAxiosRequestConfig } from "axios";

import type { User } from "@/types/api.types";

/** Khoá dấu "người đang hiện" (`lib/auth/session-switch-notice.ts`) — viết lại ở đây để test không phụ thuộc mô-đun đang kiểm. */
export const KHOA_DAU_NGUOI_HIEN = "qlts_shown_user";
/** Khoá kỷ nguyên đăng nhập (`lib/api/session-flags.ts` `LOGIN_EPOCH_KEY`). */
export const KHOA_KY_NGUYEN = "qlts_login_epoch";

export type PhanHoiGia =
  | { status: number; data?: unknown }
  | { mang: true };

export interface RequestDaNhan {
  method: string;
  url: string;
  config: InternalAxiosRequestConfig;
}

export type XuLyRequest = (config: InternalAxiosRequestConfig) => PhanHoiGia | Promise<PhanHoiGia>;

/**
 * Adapter giả: ghi MỌI request nhận được (kể cả khi `xuLy` treo), rồi trả / từ chối theo `xuLy`.
 * Không phải 2xx ⇒ `AxiosError` mang `response` — đúng hình dạng adapter thật trả sau `settle`.
 */
export function taoAdapterGia(xuLy: XuLyRequest): { adapter: AxiosAdapter; daNhan: RequestDaNhan[] } {
  const daNhan: RequestDaNhan[] = [];
  const adapter: AxiosAdapter = async (config) => {
    daNhan.push({ method: (config.method ?? "get").toLowerCase(), url: config.url ?? "", config });
    const kq = await xuLy(config);
    if ("mang" in kq) {
      throw new AxiosError("Network Error", AxiosError.ERR_NETWORK, config, {});
    }
    const response: AxiosResponse = {
      data: kq.data ?? null,
      status: kq.status,
      statusText: String(kq.status),
      headers: {},
      config,
      request: {},
    };
    if (kq.status >= 200 && kq.status < 300) return response;
    throw new AxiosError(
      `Request failed with status code ${kq.status}`,
      kq.status >= 500 ? AxiosError.ERR_BAD_RESPONSE : AxiosError.ERR_BAD_REQUEST,
      config,
      {},
      response,
    );
  };
  return { adapter, daNhan };
}

/** Lọc request đã nhận theo phương thức + đuôi đường dẫn. */
export function demRequest(daNhan: RequestDaNhan[], method: string, duoi: string): number {
  return daNhan.filter((r) => r.method === method && r.url.endsWith(duoi)).length;
}

/** Promise giải bằng tay — giữ một request "đang bay" trong lúc ca làm việc khác. */
export function hoan<T = void>(): { p: Promise<T>; giai: (v: T) => void } {
  let giai: (v: T) => void = () => undefined;
  const p = new Promise<T>((r) => {
    giai = r;
  });
  return { p, giai };
}

export type KieuDieuHuong = "href" | "assign" | "replace" | "reload";

export interface LanDieuHuong {
  kieu: KieuDieuHuong;
  url: string;
  /** `sessionStorage[qlts_shown_user]` ĐÚNG lúc điều hướng (ca ghi dấu phải xét thời điểm, không xét cuối ca). */
  dau: string | null;
}

function docDau(): string | null {
  try {
    return window.sessionStorage.getItem(KHOA_DAU_NGUOI_HIEN);
  } catch {
    return null;
  }
}

/**
 * Thay `window.location` bằng bản giả ghi mọi lối điều hướng; trang KHÔNG đổi (pathname / search giữ nguyên) để ca
 * khẳng định "ở lại". Phải gọi TRƯỚC khi request đầu tiên đi (MSW / axios có thể dựng URL từ `location.href`).
 */
export function caiLocationGia(url = "http://localhost/admissions?tab=2"): {
  nhatKy: LanDieuHuong[];
  goLai: () => void;
} {
  const goc = window.location;
  const u = new URL(url);
  const nhatKy: LanDieuHuong[] = [];
  const ghi = (kieu: KieuDieuHuong, dich: string) => nhatKy.push({ kieu, url: dich, dau: docDau() });
  const gia = {
    origin: u.origin,
    protocol: u.protocol,
    host: u.host,
    hostname: u.hostname,
    port: u.port,
    pathname: u.pathname,
    search: u.search,
    hash: "",
    assign: (dich: string) => ghi("assign", dich),
    replace: (dich: string) => ghi("replace", dich),
    reload: () => ghi("reload", ""),
    toString: () => u.href,
    get href() {
      return u.href;
    },
    set href(dich: string) {
      ghi("href", dich);
    },
  };
  Object.defineProperty(window, "location", { value: gia, writable: true, configurable: true });
  return {
    nhatKy,
    goLai: () => {
      Object.defineProperty(window, "location", { value: goc, writable: true, configurable: true });
    },
  };
}

export function cacLan(nhatKy: LanDieuHuong[], kieu: KieuDieuHuong): string[] {
  return nhatKy.filter((l) => l.kieu === kieu).map((l) => l.url);
}

/** Người dùng mẫu — tên / email giả, không phải người thật. */
export function nguoiMau(id: number): User {
  return {
    id,
    username: `nguoi${id}`,
    full_name: `Người Mẫu Số ${id}`,
    email: `nguoi${id}@vi-du.test`,
    role: "officer",
    is_active: true,
    avatar_url: null,
  } as unknown as User;
}

export function ghiKyNguyen(e: string, u: number | null): void {
  window.localStorage.setItem(KHOA_KY_NGUYEN, JSON.stringify({ e, u }));
}

export function datCookieCsrf(giaTri: string): void {
  document.cookie = `csrf_token=${giaTri}; path=/`;
}

export function xoaCookieCsrf(): void {
  document.cookie = "csrf_token=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
}

/** Chờ vài vòng vi-tác-vụ + một hẹn giờ 0 ms (React Query báo bằng hẹn giờ 0 ms). */
export async function choNhip(lan = 3): Promise<void> {
  for (let i = 0; i < lan; i += 1) {
    await new Promise<void>((r) => setTimeout(r, 0));
  }
}
