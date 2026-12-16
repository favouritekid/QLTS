// @vitest-environment jsdom
/**
 * Việc 1 lượt 2, bước 8 (I20 / W4.3 / ĐC1 owner) — tài liệu mới ở chế độ chuyển phiên với kho chung RỖNG (lần dọn trước đã lưu
 * `user: null`) mà cookie còn sống: `useAuth` khôi phục trạng thái đăng nhập từ `/users/me` để socket / danh tính chạy lại.
 *
 * Khôi phục CHỈ khi (W4.3): đang ở chế độ chuyển; cờ chặn tắt; chưa đăng nhập; dấu phiên trên CHÍNH request `/users/me` chứng
 * minh cùng phiên bây giờ (`provesSameSession`: cùng thế hệ tab, kỷ nguyên đọc được, khác rỗng, bằng nhau); id trả về khớp id
 * của kỷ nguyên. Nơi DUY NHẤT gọi `.restoreSession(` là `lib/auth/restore-session.ts` (RS-i).
 *
 * ĐC1 (owner): kích ĐÚNG MỘT lượt `/users/me` có dấu, bất kể bộ đệm (`initialData` của Hồ sơ làm truy vấn "tươi" 5 phút) — chốt
 * ở cấp mô-đun vì `useAuth` có nhiều instance (RS-k). Ngoài chế độ chuyển không kích (RS-d, RS-l — owner D9: ca R22 để gói sau).
 *
 * Lệch kế hoạch có lý do — RS-h: adapter gọi `bumpAuthGeneration()` thay `clearClientAuthState()`. `clearClientAuthState` bật cờ
 * chặn, nên vế "cờ chặn tắt" đã chặn trước và ca không còn chỉ canh vế thế hệ của vị từ (X82 / X85 sẽ không bị bắt).
 *
 * Đường thật: `useAuth` + bộ chặn Axios + adapter giả + `SocketHandler` thật với dịch vụ socket giả (`connect` được đếm).
 * Mỗi ca nạp lại mô-đun SAU khi đặt dấu. `Math.random` = 0 ⇒ trễ kết nối socket 0 ms.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, render, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, resolve, sep } from "node:path";
import type { ReactNode } from "react";

const ketNoi = vi.hoisted(() => ({ n: 0 }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/profile",
}));

vi.mock("sonner", () => ({
  toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

vi.mock("@/components/layouts/SecurityBanner", () => ({
  triggerBannerCheck: vi.fn(),
  triggerSuspiciousLoginBanner: vi.fn(),
  bumpSuspiciousLoginBanner: () => undefined,
  SecurityBanner: () => null,
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children?: ReactNode }) => <a href={href}>{children}</a>,
}));

vi.mock("@/hooks/useNotifications", () => ({
  useAddNotification: () => () => undefined,
  useMarkAsRead: () => ({ mutate: () => undefined }),
}));

vi.mock("@/hooks/useNotificationPreferences", () => ({
  useNotificationPreferences: () => ({ data: undefined }),
}));

vi.mock("@/components/notifications/NotificationDropdown", () => ({
  useNotificationsAccess: () => true,
}));

vi.mock("@/hooks/useProactiveTokenRefresh", () => ({
  useProactiveTokenRefresh: () => undefined,
}));

vi.mock("@/lib/socket/client", () => ({
  socketService: {
    getSocket: () => null,
    connect: () => {
      ketNoi.n += 1;
    },
    disconnect: () => undefined,
    isConnected: () => false,
  },
  socket: { on: () => undefined, off: () => undefined, onAny: () => undefined, offAny: () => undefined, emit: () => undefined },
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

const SRC = resolve(__dirname, "..");
const B = nguoiMau(9);

/** Việc adapter làm NGAY trước khi trả `/users/me` (đổi phiên giữa chừng). */
let truocKhiTra: () => void;
let meTraVe: User;
let giuMe: { p: Promise<void>; giai: (v: void) => void } | null;
/** Thân phản hồi `PUT /api/profile` (cập nhật hồ sơ thành công — RS-q). */
let hoSoTraVe: User;
let daNhan: RequestDaNhan[];

async function napMoi(coDau: boolean) {
  if (coDau) window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
  vi.resetModules();
  const client = await import("@/lib/api/client");
  const flags = await import("@/lib/api/session-flags");
  flags.setApiLoggedOut(false);
  const gia = taoAdapterGia(async (config) => {
    if ((config.url ?? "").endsWith("/users/me")) {
      if (giuMe) await giuMe.p;
      truocKhiTra();
      return { status: 200, data: meTraVe };
    }
    if ((config.method ?? "").toLowerCase() === "put" && (config.url ?? "").endsWith("/profile")) {
      return { status: 200, data: hoSoTraVe };
    }
    return { status: 404, data: {} };
  });
  daNhan = gia.daNhan;
  client.api.defaults.adapter = gia.adapter;
  const { useAuth } = await import("./useAuth");
  const { SocketHandler } = await import("@/components/layouts/SocketHandler");
  const { NavUser } = await import("@/components/layouts/dashboard/NavUser");
  const { ProfileClient } = await import("@/app/(dashboard)/profile/_components/ProfileClient");
  const { useAuthStore } = await import("@/lib/stores/auth.store");
  const restore = await import("@/lib/auth/restore-session");
  const notice = await import("@/lib/auth/session-switch-notice");
  const qc = new QueryClient({ defaultOptions: { queries: { staleTime: 5 * 60 * 1000, retry: false } } });
  const Boc = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  function DungAuth() {
    useAuth();
    return null;
  }
  return { client, flags, useAuth, SocketHandler, NavUser, ProfileClient, useAuthStore, restore, notice, qc, Boc, DungAuth };
}

const soGetMe = () => demRequest(daNhan, "get", "/users/me");

/**
 * Người trong `localStorage["auth-storage"]` — thứ tài liệu SAU đọc lại với `isAuthenticated = !!user`
 * (`onRehydrateStorage` của `auth.store.ts`). Khoá vắng (chưa lần ghi kho nào) ⇒ `null`.
 */
function nguoiTrongBoNhoChung(): User | null {
  const tho = window.localStorage.getItem("auth-storage");
  if (tho === null) return null;
  return (JSON.parse(tho) as { state: { user: User | null } }).state.user;
}

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  ghiKyNguyen("K", 9);
  ketNoi.n = 0;
  truocKhiTra = () => undefined;
  meTraVe = B;
  giuMe = null;
  hoSoTraVe = B;
  vi.spyOn(Math, "random").mockReturnValue(0);
});

describe("Khôi phục trạng thái đăng nhập trong chế độ chuyển (W4.3)", () => {
  it("RS-a: chế độ chuyển, kho rỗng, kỷ nguyên {K, u:9}; /users/me trả id 9 ⇒ isAuthenticated = true, socket kết nối", async () => {
    const m = await napMoi(true);
    render(
      <>
        <m.DungAuth />
        <m.SocketHandler />
      </>,
      { wrapper: m.Boc },
    );

    await waitFor(() => expect(m.useAuthStore.getState().isAuthenticated).toBe(true));
    await waitFor(() => expect(ketNoi.n).toBeGreaterThan(0));
  });

  it("RS-b: kỷ nguyên đổi sang K2 trước khi /users/me trả ⇒ vẫn chưa đăng nhập, socket 0 lần", async () => {
    truocKhiTra = () => ghiKyNguyen("K2", 9);
    const m = await napMoi(true);
    render(
      <>
        <m.DungAuth />
        <m.SocketHandler />
      </>,
      { wrapper: m.Boc },
    );

    await waitFor(() => expect(m.qc.getQueryState(["auth", "me"])?.status).toBe("success"));
    await act(async () => {
      await choNhip();
    });
    expect(m.useAuthStore.getState().isAuthenticated).toBe(false);
    expect(ketNoi.n).toBe(0);
  });

  it("RS-c: khoá kỷ nguyên bị xoá trước khi /users/me trả ⇒ vẫn chưa đăng nhập", async () => {
    truocKhiTra = () => window.localStorage.removeItem("qlts_login_epoch");
    const m = await napMoi(true);
    render(<m.DungAuth />, { wrapper: m.Boc });

    await waitFor(() => expect(m.qc.getQueryState(["auth", "me"])?.status).toBe("success"));
    await act(async () => {
      await choNhip();
    });
    expect(m.useAuthStore.getState().isAuthenticated).toBe(false);
  });

  it("RS-f: /users/me trả id 7 trong khi kỷ nguyên nói u = 9 ⇒ vẫn chưa đăng nhập", async () => {
    meTraVe = nguoiMau(7);
    const m = await napMoi(true);
    render(<m.DungAuth />, { wrapper: m.Boc });

    await waitFor(() => expect(m.qc.getQueryState(["auth", "me"])?.status).toBe("success"));
    await act(async () => {
      await choNhip();
    });
    expect(m.useAuthStore.getState().isAuthenticated).toBe(false);
  });

  it("RS-g: khôi phục KHÔNG sang thế hệ mới và KHÔNG đổi cờ chặn", async () => {
    giuMe = hoan<void>();
    const m = await napMoi(true);
    render(<m.DungAuth />, { wrapper: m.Boc });
    await waitFor(() => expect(soGetMe()).toBe(1));
    const theHeTruoc = m.flags.getAuthGeneration();
    const coTruoc = m.flags.isApiLoggedOut();

    giuMe.giai();
    await waitFor(() => expect(m.useAuthStore.getState().isAuthenticated).toBe(true));

    expect(m.flags.getAuthGeneration()).toBe(theHeTruoc);
    expect(m.flags.isApiLoggedOut()).toBe(coTruoc);
  });

  it("RS-h: thế hệ tab tăng trước khi /users/me trả (cờ chặn vẫn tắt) ⇒ vẫn chưa đăng nhập", async () => {
    const m = await napMoi(true);
    truocKhiTra = () => {
      m.flags.bumpAuthGeneration();
    };
    render(<m.DungAuth />, { wrapper: m.Boc });

    await waitFor(() => expect(m.qc.getQueryState(["auth", "me"])?.status).toBe("success"));
    await act(async () => {
      await choNhip();
    });
    expect(m.flags.isApiLoggedOut()).toBe(false);
    expect(m.useAuthStore.getState().isAuthenticated).toBe(false);
  });
});

describe("Ngoài chế độ chuyển — không đổi gì (owner D9)", () => {
  it("RS-d: KHÔNG chế độ chuyển, kho rỗng ⇒ 0 GET /users/me, chưa đăng nhập", async () => {
    const m = await napMoi(false);
    render(<m.DungAuth />, { wrapper: m.Boc });
    await act(async () => {
      await choNhip(5);
    });

    expect(soGetMe()).toBe(0);
    expect(m.useAuthStore.getState().isAuthenticated).toBe(false);
  });

  it("RS-l: KHÔNG chế độ chuyển, kho rỗng, Hồ sơ có initialData B ⇒ 0 GET /users/me, chưa đăng nhập", async () => {
    const m = await napMoi(false);
    render(<m.ProfileClient initialUser={B} />, { wrapper: m.Boc });
    await act(async () => {
      await choNhip(5);
    });

    expect(soGetMe()).toBe(0);
    expect(m.useAuthStore.getState().isAuthenticated).toBe(false);
  });
});

describe("Gọi thẳng restoreAuthenticatedFromServer", () => {
  /** Một request `/users/me` THẬT qua `api` để lấy config có dấu phiên do bộ chặn đóng. */
  async function configCoDau(m: Awaited<ReturnType<typeof napMoi>>) {
    await m.client.api.get("/api/users/me");
    return daNhan[daNhan.length - 1].config;
  }

  it("RS-d2: KHÔNG chế độ chuyển, dấu tươi, id khớp ⇒ trả false, kho không đổi", async () => {
    const m = await napMoi(false);
    const config = await configCoDau(m);

    expect(m.restore.restoreAuthenticatedFromServer(B, config)).toBe(false);
    expect(m.useAuthStore.getState().isAuthenticated).toBe(false);
    expect(m.useAuthStore.getState().user).toBeNull();
  });

  it("RS-e: chế độ chuyển, config KHÔNG mang khoá dấu ⇒ false", async () => {
    const m = await napMoi(true);

    expect(m.restore.restoreAuthenticatedFromServer(B, {})).toBe(false);
    expect(m.useAuthStore.getState().isAuthenticated).toBe(false);
  });

  it("đối chứng: chế độ chuyển, config có dấu tươi, id khớp ⇒ true", async () => {
    const m = await napMoi(true);
    const config = await configCoDau(m);

    expect(m.restore.restoreAuthenticatedFromServer(B, config)).toBe(true);
    expect(m.useAuthStore.getState().isAuthenticated).toBe(true);
  });
});

describe("ĐC1 — kích đúng một lượt /users/me có dấu, bất kể bộ đệm", () => {
  it("RS-j: chế độ chuyển, kho rỗng, Hồ sơ initialData B ⇒ đúng 1 GET /users/me mang dấu; B khớp ⇒ đăng nhập + socket", async () => {
    const m = await napMoi(true);
    render(
      <>
        <m.ProfileClient initialUser={B} />
        <m.SocketHandler />
      </>,
      { wrapper: m.Boc },
    );

    await waitFor(() => expect(m.useAuthStore.getState().isAuthenticated).toBe(true));
    expect(soGetMe()).toBe(1);
    expect(m.client.readStampOnConfig(daNhan[0].config)).not.toBeNull();
    await waitFor(() => expect(ketNoi.n).toBeGreaterThan(0));
  });

  it("RS-k: nhiều instance useAuth; phản hồi lệch (không khôi phục) rồi dựng thêm instance ⇒ tổng vẫn đúng 1 GET", async () => {
    meTraVe = nguoiMau(7); // lệch u = 9 ⇒ không khôi phục, chế độ vẫn bật, kho vẫn rỗng
    const m = await napMoi(true);
    const { rerender } = render(
      <>
        <m.ProfileClient initialUser={B} />
        <m.NavUser isCollapsed={false} />
      </>,
      { wrapper: m.Boc },
    );
    await waitFor(() => expect(soGetMe()).toBe(1));
    await waitFor(() => expect(m.qc.getQueryState(["auth", "me"])?.fetchStatus).toBe("idle"));

    rerender(
      <>
        <m.ProfileClient initialUser={B} />
        <m.NavUser isCollapsed={false} />
        <m.NavUser isCollapsed={true} />
        <m.DungAuth />
      </>,
    );
    await act(async () => {
      await choNhip(5);
    });

    expect(m.useAuthStore.getState().isAuthenticated).toBe(false);
    expect(soGetMe()).toBe(1);
  });

  it("RS-m: chế độ chuyển nhưng ĐÃ đăng nhập (rehydrate có người) ⇒ không kích (0 GET khi Hồ sơ có initialData tươi)", async () => {
    const m = await napMoi(true);
    m.useAuthStore.setState({ user: B, isAuthenticated: true });
    render(<m.ProfileClient initialUser={B} />, { wrapper: m.Boc });
    await act(async () => {
      await choNhip(5);
    });

    expect(soGetMe()).toBe(0);
  });
});

describe("Codex M4 / M6 — ghi người vào kho chung (`mayWriteServerUserToStore` của useAuth)", () => {
  it("RS-n: như RS-b, kỷ nguyên mới của NGƯỜI KHÁC (u:7) trước khi /users/me trả B ⇒ khôi phục bị từ chối VÀ B không vào kho chung (bộ nhớ lẫn auth-storage)", async () => {
    // Tình huống thật (Codex M4): phản hồi của người cũ về SAU khi tab khác đăng nhập người khác. Kho rỗng ⇒ listener kỷ nguyên
    // chỉ tăng thế hệ, KHÔNG bật cờ chặn (`login-epoch-listener.ts:58-61`). Thiếu điều kiện mới, hiệu ứng đồng bộ kho chép B vào
    // kho ⇒ tài liệu sau đọc lại kho với `isAuthenticated = !!user` = true mà không qua cổng khôi phục (vòng qua I20).
    truocKhiTra = () => ghiKyNguyen("K2", 7);
    const m = await napMoi(true);
    render(<m.DungAuth />, { wrapper: m.Boc });

    // Đối chứng dương: phản hồi B ĐÃ vào bộ đệm — từ đây chỉ còn hiệu ứng đồng bộ quyết có chép vào kho hay không.
    await waitFor(() => expect(m.qc.getQueryData<User>(["auth", "me"])?.id).toBe(B.id));
    await act(async () => {
      await choNhip();
    });
    // Điều kiện của ca: cờ chặn TẮT, vẫn chế độ chuyển — chỉ điều kiện mới đứng giữa phản hồi và kho.
    expect(m.flags.isApiLoggedOut()).toBe(false);
    expect(m.notice.isSessionSwitchPending()).toBe(true);

    expect(m.useAuthStore.getState().isAuthenticated).toBe(false);
    expect(m.useAuthStore.getState().user).toBeNull();
    expect(nguoiTrongBoNhoChung()).toBeNull();
  });

  it("RS-o: ĐÃ đăng nhập (kho B); /users/me đang bay thì tab khác đăng nhập người khác (cờ chặn + thế hệ mới + dấu); phản hồi C về SAU ⇒ kho KHÔNG bị ghi", async () => {
    // Khoá ổn định cho chốt `f900d543`, thay X305 (phụ thuộc nhịp). Thứ tự do lời hứa giữ phản hồi quyết, không do hẹn giờ.
    // Kho ĐÃ đăng nhập ⇒ điều kiện "chế độ chuyển + chưa đăng nhập" không áp: chỉ còn cờ chặn đứng giữa phản hồi và kho.
    const C = nguoiMau(7);
    meTraVe = C;
    const giu = hoan<void>();
    giuMe = giu;
    const m = await napMoi(false);
    m.useAuthStore.setState({ user: B, isAuthenticated: true });
    render(<m.DungAuth />, { wrapper: m.Boc });
    await waitFor(() => expect(soGetMe()).toBe(1));

    // Như `login-epoch-listener.ts:59-65` khi lần đăng nhập mới là của NGƯỜI KHÁC (bỏ phần che màn hình + điều hướng).
    act(() => {
      m.flags.setApiLoggedOut(true);
      m.flags.bumpAuthGeneration();
      m.notice.rememberShownUser(B.id);
    });
    let soLanGhiKho = 0;
    const boNghe = m.useAuthStore.subscribe(() => {
      soLanGhiKho += 1;
    });
    try {
      giu.giai();
      // Đối chứng dương: phản hồi C ĐÃ vào bộ đệm — bộ chặn không lọc phản hồi thành công.
      await waitFor(() => expect(m.qc.getQueryData<User>(["auth", "me"])?.id).toBe(C.id));
      await act(async () => {
        await choNhip();
      });
    } finally {
      boNghe();
    }

    // Điều kiện của ca: vẫn đã đăng nhập (listener kỷ nguyên không dọn kho).
    expect(m.useAuthStore.getState().isAuthenticated).toBe(true);
    expect(soLanGhiKho).toBe(0);
    expect(m.useAuthStore.getState().user).toEqual(B);
    expect(nguoiTrongBoNhoChung()).toEqual(B);
  });

  it("RS-p: chế độ chuyển nhưng ĐÃ đăng nhập (kho B, tên cũ); /users/me trả B tên mới ⇒ kho được đồng bộ như trước", async () => {
    // Giới hạn của điều kiện mới: nó chỉ chặn khi CHƯA đăng nhập. Chặn mọi lúc ở chế độ chuyển thì kho kẹt dữ liệu cũ suốt
    // tài liệu (chế độ chỉ tắt ở trang đăng nhập) ⇒ ca này đỏ.
    const bMoi: User = { ...B, full_name: "Người Mẫu Số 9 (tên mới)" };
    meTraVe = bMoi;
    const m = await napMoi(true);
    m.useAuthStore.setState({ user: B, isAuthenticated: true });
    render(<m.DungAuth />, { wrapper: m.Boc });

    await waitFor(() => expect(m.useAuthStore.getState().user?.full_name).toBe(bMoi.full_name));
    // Điều kiện của ca: tài liệu VẪN ở chế độ chuyển.
    expect(m.notice.isSessionSwitchPending()).toBe(true);
    expect(nguoiTrongBoNhoChung()?.full_name).toBe(bMoi.full_name);
  });

  it("RS-q: chế độ chuyển, khôi phục bị từ chối (id lệch) ⇒ chưa đăng nhập; cập nhật hồ sơ THÀNH CÔNG ⇒ người trả về KHÔNG vào kho chung", async () => {
    // Rà §6, lối ghi thứ hai cùng khuôn M4: khung dashboard không chặn theo `isAuthenticated` và form Hồ sơ hiện người của
    // `/users/me` ⇒ người dùng gửi được. Không qua cổng, `onSuccess` chép thẳng người trả về vào kho chung.
    meTraVe = nguoiMau(7); // lệch u = 9 ⇒ không khôi phục (như RS-f / RS-k)
    const hoSoMoi: User = { ...nguoiMau(7), full_name: "Người Mẫu Số 7 (sửa hồ sơ)" };
    hoSoTraVe = hoSoMoi;
    const m = await napMoi(true);
    const { result } = renderHook(() => m.useAuth(), { wrapper: m.Boc });
    await waitFor(() => expect(m.qc.getQueryState(["auth", "me"])?.status).toBe("success"));
    await act(async () => {
      await choNhip();
    });
    // Điều kiện của ca: chế độ chuyển, CHƯA đăng nhập.
    expect(m.notice.isSessionSwitchPending()).toBe(true);
    expect(m.useAuthStore.getState().isAuthenticated).toBe(false);

    const ketQua: { nguoi?: User } = {};
    await act(async () => {
      ketQua.nguoi = await result.current.updateProfileAsync({ full_name: "Người Mẫu Số 7 (sửa hồ sơ)" });
      await choNhip();
    });

    // Đối chứng dương: PUT đã đi và lần cập nhật THÀNH CÔNG (`onSuccess` chạy xong trước khi lời hứa trả về).
    expect(demRequest(daNhan, "put", "/profile")).toBe(1);
    expect(ketQua.nguoi?.full_name).toBe(hoSoMoi.full_name);

    expect(m.useAuthStore.getState().user).toBeNull();
    expect(nguoiTrongBoNhoChung()).toBeNull();
  });
});

describe("Khoá tĩnh", () => {
  function tepMa(thuMuc: string): string[] {
    const ra: string[] = [];
    for (const ten of readdirSync(thuMuc)) {
      const p = join(thuMuc, ten);
      if (statSync(p).isDirectory()) {
        if (ten === "node_modules" || ten === "e2e") continue;
        ra.push(...tepMa(p));
      } else if (/\.(ts|tsx)$/.test(ten) && !/\.test\.(ts|tsx)$/.test(ten)) {
        ra.push(p);
      }
    }
    return ra;
  }

  it("RS-i: `.restoreSession(` chỉ xuất hiện ở đúng 1 tệp mã: lib/auth/restore-session.ts", () => {
    const co = tepMa(SRC)
      .filter((p) => readFileSync(p, "utf-8").includes(".restoreSession("))
      .map((p) => relative(SRC, p).split(sep).join("/"));

    expect(co).toEqual(["lib/auth/restore-session.ts"]);
  });
});
