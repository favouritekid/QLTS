// @vitest-environment jsdom
/**
 * Việc 1 lượt 2, bước 8 (I16 / I18) — trong chế độ chuyển phiên, giao diện KHÔNG BAO GIỜ hiện người cũ (người trong kho chung)
 * và báo "Phiên đăng nhập đã chuyển sang tài khoản khác." đúng một lần khi người mới khác người cũ.
 *
 * Bất biến I18 đo bằng `MutationObserver` trên `document.body` với `characterDataOldValue`: mọi nút chữ từng mang tên / email
 * của người cũ — kể cả một nhịp vẽ bị ghi đè ngay sau đó (giá trị cũ của nút chữ) — đều bị ghi lại. Không đếm nút bị GỠ (người
 * cũ đang hiện TRƯỚC mốc thì được phép, gỡ đi là đúng).
 *
 * Đường thật: `useAuth` + bộ chặn Axios + adapter giả trên `api`. Mỗi ca nạp lại mô-đun (chế độ chuyển đọc dấu một lần lúc nạp).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

const toastInfo = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/profile",
}));

vi.mock("sonner", () => ({
  toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: toastInfo },
}));

vi.mock("@/components/layouts/SecurityBanner", () => ({
  triggerBannerCheck: vi.fn(),
  triggerSuspiciousLoginBanner: vi.fn(),
  SecurityBanner: () => null,
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children?: ReactNode }) => <a href={href}>{children}</a>,
}));

import {
  KHOA_DAU_NGUOI_HIEN,
  choNhip,
  demRequest,
  ghiKyNguyen,
  hoan,
  nguoiMau,
  taoAdapterGia,
  type RequestDaNhan,
} from "@/test/phien-luot2";
import type { User } from "@/types/api.types";

const CAU_DA_CHUYEN = "Phiên đăng nhập đã chuyển sang tài khoản khác.";
const X = nguoiMau(7);
const Y = nguoiMau(9);

/** `/users/me`: trả người `nguoi` (sau `treMs` nếu có) hoặc treo tới khi `giaiTreo()`. */
let meTraVe: { nguoi: User; treMs?: number; treo?: boolean };
let treo = hoan<void>();
let daNhan: RequestDaNhan[];

async function napMoi() {
  vi.resetModules();
  const { api } = await import("@/lib/api/client");
  const flags = await import("@/lib/api/session-flags");
  flags.setApiLoggedOut(false);
  const gia = taoAdapterGia(async (config) => {
    if ((config.url ?? "").endsWith("/users/me")) {
      if (meTraVe.treo) await treo.p;
      if (meTraVe.treMs) await new Promise((r) => setTimeout(r, meTraVe.treMs));
      return { status: 200, data: meTraVe.nguoi };
    }
    return { status: 404, data: {} };
  });
  daNhan = gia.daNhan;
  api.defaults.adapter = gia.adapter;
  const { NavUser } = await import("./NavUser");
  const { ProfileClient } = await import("@/app/(dashboard)/profile/_components/ProfileClient");
  const { EditProfileForm } = await import("@/components/forms/EditProfileForm");
  const { useAuthStore } = await import("@/lib/stores/auth.store");
  const notice = await import("@/lib/auth/session-switch-notice");
  const qc = new QueryClient({ defaultOptions: { queries: { staleTime: 5 * 60 * 1000, retry: false } } });
  const Boc = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  return { NavUser, ProfileClient, EditProfileForm, useAuthStore, notice, qc, Boc };
}

/** Ghi mọi lần tên / email của `nguoi` xuất hiện trong `document.body` kể từ lúc gọi (kể cả nhịp vẽ bị ghi đè ngay). */
function theoDoiNguoi(nguoi: User) {
  const khoa = [nguoi.full_name, nguoi.email].filter((k): k is string => typeof k === "string" && k.length > 0);
  const thay: string[] = [];
  const kiem = (t: string | null | undefined) => {
    if (t && khoa.some((k) => t.includes(k))) thay.push(t);
  };
  const xuLy = (ds: MutationRecord[]) => {
    for (const d of ds) {
      if (d.type === "characterData") {
        kiem(d.oldValue);
        kiem(d.target.textContent);
      }
      d.addedNodes.forEach((n) => kiem(n.textContent));
    }
  };
  const obs = new MutationObserver(xuLy);
  obs.observe(document.body, { subtree: true, childList: true, characterData: true, characterDataOldValue: true });
  return {
    thay,
    ngung: () => {
      xuLy(obs.takeRecords());
      obs.disconnect();
    },
  };
}

const coKhungCho = () => document.body.querySelector(".animate-pulse") !== null;

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  ghiKyNguyen("K", 9);
  toastInfo.mockReset();
  treo = hoan<void>();
  meTraVe = { nguoi: Y };
});

afterEach(() => {
  treo.giai();
  vi.useRealTimers();
});

describe("Tài liệu mới ở chế độ chuyển — không hiện người cũ (I18)", () => {
  it("SW8: dấu '7', kho giữ X; /users/me trả Y sau 500 ms ⇒ 0 lần X kể cả nhịp vẽ ngay sau khi me về; cuối cùng hiện Y", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    meTraVe = { nguoi: Y, treMs: 500 };
    vi.useFakeTimers();
    const m = await napMoi();
    m.useAuthStore.setState({ user: X, isAuthenticated: true });
    const doi = theoDoiNguoi(X);

    render(<m.NavUser isCollapsed={false} />, { wrapper: m.Boc });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(coKhungCho()).toBe(true);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(600);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    doi.ngung();

    expect(doi.thay).toEqual([]);
    expect(screen.getByText(Y.full_name as string)).toBeInTheDocument();
  });

  it("SW8b: chế độ chuyển, kho giữ X, /users/me treo; EditProfileForm (không initialData) ⇒ không hiện X (form chưa dựng)", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    meTraVe = { nguoi: Y, treo: true };
    const m = await napMoi();
    m.useAuthStore.setState({ user: X, isAuthenticated: true });
    const doi = theoDoiNguoi(X);

    const { container } = render(<m.EditProfileForm />, { wrapper: m.Boc });
    await waitFor(() => expect(demRequest(daNhan, "get", "/users/me")).toBe(1));
    await act(async () => {
      await choNhip();
    });
    doi.ngung();

    expect(container.querySelector("input")).toBeNull();
    expect(doi.thay).toEqual([]);
  });

  it("SW10: takeShownUserMark() chạy TRƯỚC (hiệu ứng ProfileClient) rồi mới dựng NavUser ⇒ vẫn 0 lần X", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    meTraVe = { nguoi: Y, treo: true };
    const m = await napMoi();
    m.useAuthStore.setState({ user: X, isAuthenticated: true });
    m.notice.takeShownUserMark();
    const doi = theoDoiNguoi(X);

    render(<m.NavUser isCollapsed={false} />, { wrapper: m.Boc });
    await waitFor(() => expect(demRequest(daNhan, "get", "/users/me")).toBe(1));
    await act(async () => {
      await choNhip();
    });
    doi.ngung();

    expect(coKhungCho()).toBe(true);
    expect(doi.thay).toEqual([]);
  });

  it("SW11: chế độ chuyển, kho chung rỗng ⇒ adapter nhận đúng 1 GET /users/me; NavUser hiện Y", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    const m = await napMoi();
    m.useAuthStore.setState({ user: null, isAuthenticated: false });

    render(<m.NavUser isCollapsed={false} />, { wrapper: m.Boc });

    expect(await screen.findByText(Y.full_name as string)).toBeInTheDocument();
    expect(demRequest(daNhan, "get", "/users/me")).toBe(1);
  });

  it("SW12: endSessionSwitch() ⇒ luật trở lại 'me ?? kho' (đăng nhập lại cùng tài liệu hiện người vừa setAuth)", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    meTraVe = { nguoi: Y, treo: true };
    const m = await napMoi();
    act(() => {
      m.notice.endSessionSwitch();
      m.useAuthStore.setState({ user: X, isAuthenticated: true });
    });

    render(<m.NavUser isCollapsed={false} />, { wrapper: m.Boc });

    expect(await screen.findByText(X.full_name as string)).toBeInTheDocument();
  });

  it("SW21: chế độ chuyển, kho rỗng, /users/me treo; dựng NavUser rồi ProfileClient(initialUser Y) ⇒ NavUser hiện Y khi request còn treo", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    meTraVe = { nguoi: Y, treo: true };
    const m = await napMoi();
    m.useAuthStore.setState({ user: null, isAuthenticated: false });
    let daGiai = false;
    void treo.p.then(() => {
      daGiai = true;
    });

    render(
      <>
        <m.NavUser isCollapsed={false} />
        <m.ProfileClient initialUser={Y} />
      </>,
      { wrapper: m.Boc },
    );

    expect(await screen.findByText(Y.full_name as string)).toBeInTheDocument();
    expect(daGiai).toBe(false);
  });
});

describe("Ngoài chế độ chuyển — như hôm nay (giới hạn của luật)", () => {
  it("SW9: KHÔNG có dấu ⇒ NavUser hiện người trong kho ngay sau mount (trước khi /users/me về)", async () => {
    meTraVe = { nguoi: X, treo: true };
    const m = await napMoi();
    m.useAuthStore.setState({ user: X, isAuthenticated: true });

    render(<m.NavUser isCollapsed={false} />, { wrapper: m.Boc });

    expect(await screen.findByText(X.full_name as string)).toBeInTheDocument();
  });

  it("SW9-b: KHÔNG có dấu, kho rỗng ⇒ không gọi /users/me", async () => {
    const m = await napMoi();
    m.useAuthStore.setState({ user: null, isAuthenticated: false });

    render(<m.NavUser isCollapsed={false} />, { wrapper: m.Boc });
    await act(async () => {
      await choNhip(5);
    });

    expect(demRequest(daNhan, "get", "/users/me")).toBe(0);
  });
});

describe("Báo chuyển tài khoản ở Hồ sơ (I16)", () => {
  it("SW3: dấu '7', initialUser id 9 ⇒ toast đúng câu đúng 1 lần; dấu bị xoá; dựng lại ⇒ 0 lần nữa", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    const m = await napMoi();

    const lan1 = render(<m.ProfileClient initialUser={Y} />, { wrapper: m.Boc });
    await waitFor(() => expect(toastInfo).toHaveBeenCalledTimes(1));
    expect(toastInfo).toHaveBeenCalledWith(CAU_DA_CHUYEN);
    expect(window.sessionStorage.getItem(KHOA_DAU_NGUOI_HIEN)).toBeNull();
    lan1.unmount();

    render(<m.ProfileClient initialUser={Y} />, { wrapper: m.Boc });
    await act(async () => {
      await choNhip();
    });

    expect(toastInfo).toHaveBeenCalledTimes(1);
  });

  it("SW4: dấu '9', initialUser id 9 ⇒ 0 toast; dấu bị xoá", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "9");
    const m = await napMoi();

    render(<m.ProfileClient initialUser={Y} />, { wrapper: m.Boc });
    await waitFor(() => expect(window.sessionStorage.getItem(KHOA_DAU_NGUOI_HIEN)).toBeNull());

    expect(toastInfo).not.toHaveBeenCalled();
  });
});

describe("Chuyển trong ứng dụng (không tải lại tài liệu)", () => {
  it("SW19: NavUser đang hiện X; rememberShownUser(7) ⇒ từ mốc này 0 lần X; ProfileClient(initialUser 9) ⇒ toast đúng 1 lần", async () => {
    meTraVe = { nguoi: X, treo: true };
    const m = await napMoi();
    m.useAuthStore.setState({ user: X, isAuthenticated: true });
    const { rerender } = render(<m.NavUser isCollapsed={false} />, { wrapper: m.Boc });
    await screen.findByText(X.full_name as string);

    const doi = theoDoiNguoi(X);
    act(() => {
      m.notice.rememberShownUser(7);
    });
    await act(async () => {
      await choNhip();
    });
    expect(coKhungCho()).toBe(true);
    expect(screen.queryByText(X.full_name as string)).toBeNull();

    rerender(
      <>
        <m.NavUser isCollapsed={false} />
        <m.ProfileClient initialUser={Y} />
      </>,
    );
    await waitFor(() => expect(toastInfo).toHaveBeenCalledTimes(1));
    doi.ngung();

    expect(doi.thay).toEqual([]);
    expect(toastInfo).toHaveBeenCalledWith(CAU_DA_CHUYEN);
  });

  it("SW20: như SW19 nhưng initialUser cùng người (id 7) ⇒ 0 toast; NavUser cuối cùng hiện người id 7", async () => {
    meTraVe = { nguoi: X, treo: true };
    const m = await napMoi();
    m.useAuthStore.setState({ user: X, isAuthenticated: true });
    const { rerender } = render(<m.NavUser isCollapsed={false} />, { wrapper: m.Boc });
    await screen.findByText(X.full_name as string);

    act(() => {
      m.notice.rememberShownUser(7);
    });
    rerender(
      <>
        <m.NavUser isCollapsed={false} />
        <m.ProfileClient initialUser={X} />
      </>,
    );

    expect(await screen.findByText(X.full_name as string)).toBeInTheDocument();
    await act(async () => {
      await choNhip();
    });
    expect(toastInfo).not.toHaveBeenCalled();
  });
});
