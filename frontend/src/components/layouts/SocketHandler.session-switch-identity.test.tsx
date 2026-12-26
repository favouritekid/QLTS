// @vitest-environment jsdom
/**
 * Việc 1 lượt 2, bước 8 (I18) — `SocketHandler` hỏi "ai đang đăng nhập" bằng CÙNG luật với giao diện (`pickSessionUser`):
 * trong chế độ chuyển phiên, người trong kho chung (người CŨ) KHÔNG được dùng; chỉ `/users/me` trong bộ đệm.
 *
 * Sự kiện `user_deactivated` của người CŨ tới tab đã chuyển sang người MỚI không được đăng xuất người mới (SK1, SK3); của chính
 * người mới thì như hôm nay (SK2). Ngoài chế độ: như hôm nay (SK4 — phải xanh trên nền). Nhắc lịch hẹn theo người mới (SK5).
 *
 * Giả: hook thông báo, refresh chủ động, banner, toast, socket. Kho xác thực và bộ đệm React Query là hàng thật.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, render } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const demDon = vi.hoisted(() => ({ n: 0 }));
const goiToast = vi.hoisted(() => [] as Array<{ loai: string; tieuDe: unknown }>);

// Nút trong thông báo chuyển trang bằng bộ chuyển trang của Next; tệp này không đo việc ấy nên giả rỗng.
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }) }));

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

vi.mock("@/components/layouts/SecurityBanner", () => ({
  bumpSuspiciousLoginBanner: () => undefined,
}));

vi.mock("sonner", () => ({
  toast: {
    success: (tieuDe: unknown) => goiToast.push({ loai: "success", tieuDe }),
    error: (tieuDe: unknown) => goiToast.push({ loai: "error", tieuDe }),
    info: (tieuDe: unknown) => goiToast.push({ loai: "info", tieuDe }),
    warning: (tieuDe: unknown) => goiToast.push({ loai: "warning", tieuDe }),
  },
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

type BoNhanSuKien = (...args: unknown[]) => void;
const socketStub = vi.hoisted(() => ({
  handlers: new Map<string, Array<(...args: unknown[]) => void>>(),
  on(event: string, handler: (...args: unknown[]) => void) {
    const list = this.handlers.get(event) ?? [];
    list.push(handler);
    this.handlers.set(event, list);
  },
  off(event: string, handler: (...args: unknown[]) => void) {
    this.handlers.set(
      event,
      (this.handlers.get(event) ?? []).filter((h) => h !== handler),
    );
  },
  fire(event: string, ...args: unknown[]) {
    for (const handler of [...(this.handlers.get(event) ?? [])]) handler(...args);
  },
}));

vi.mock("@/lib/socket/client", () => ({
  socketService: {
    getSocket: () => ({ ...socketStub, onAny: () => undefined, offAny: () => undefined, emit: () => undefined, connected: true }),
    connect: () => undefined,
    disconnect: () => undefined,
    isConnected: () => true,
  },
  socket: {
    on: (event: string, handler: BoNhanSuKien) => socketStub.on(event, handler),
    off: (event: string, handler: BoNhanSuKien) => socketStub.off(event, handler),
    onAny: () => undefined,
    offAny: () => undefined,
    emit: () => undefined,
  },
}));

import { SocketHandler, USER_DEACTIVATED_REDIRECT_DELAY_MS } from "./SocketHandler";
import { setApiLoggedOut } from "@/lib/api/session-flags";
import { AUTH_ME_QUERY_KEY } from "@/lib/auth/session-user";
import { _resetSessionSwitchForTests, rememberShownUser } from "@/lib/auth/session-switch-notice";
import { useAuthStore } from "@/lib/stores/auth.store";
import { caiLocationGia, cacLan, nguoiMau, type LanDieuHuong } from "@/test/phien-luot2";

const X = nguoiMau(7);
const Y = nguoiMau(9);

let nhatKy: LanDieuHuong[];
let goLai: () => void;

async function dung(me?: typeof Y) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  if (me) qc.setQueryData(AUTH_ME_QUERY_KEY, me);
  render(
    <QueryClientProvider client={qc}>
      <SocketHandler />
    </QueryClientProvider>,
  );
  await act(async () => {
    socketStub.fire("connect");
    await Promise.resolve();
  });
}

async function phat(event: string, payload: unknown) {
  await act(async () => {
    socketStub.fire(event, payload);
    await Promise.resolve();
  });
}

async function choQua(ms: number) {
  await act(async () => {
    vi.advanceTimersByTime(ms);
    await Promise.resolve();
  });
}

const khoa = (userId: number) => ({ user_id: userId, username: `nguoi${userId}`, old_status: "active", reason: "thử", actor_id: 1 });

beforeEach(() => {
  socketStub.handlers.clear();
  goiToast.length = 0;
  demDon.n = 0;
  window.localStorage.clear();
  window.sessionStorage.clear();
  _resetSessionSwitchForTests();
  setApiLoggedOut(false);
  ({ nhatKy, goLai } = caiLocationGia("http://localhost/leads"));
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  goLai();
  setApiLoggedOut(false);
  _resetSessionSwitchForTests();
  useAuthStore.setState({ user: null, isAuthenticated: false });
});

describe("user_deactivated trong chế độ chuyển phiên", () => {
  it("SK1: chế độ chuyển, kho X (7), me Y (9); sự kiện cho 7 ⇒ không dọn phiên, không điều hướng", async () => {
    useAuthStore.setState({ user: X, isAuthenticated: true });
    rememberShownUser(7);
    await dung(Y);

    await phat("user_deactivated", khoa(7));
    await choQua(USER_DEACTIVATED_REDIRECT_DELAY_MS + 100);

    expect(demDon.n).toBe(0);
    expect(cacLan(nhatKy, "href")).toEqual([]);
  });

  it("SK2: chế độ chuyển, me Y (9); sự kiện cho 9 ⇒ báo + dọn phiên + sang force_login như hôm nay", async () => {
    useAuthStore.setState({ user: X, isAuthenticated: true });
    rememberShownUser(7);
    await dung(Y);

    await phat("user_deactivated", khoa(9));
    expect(demDon.n).toBe(1);
    await choQua(USER_DEACTIVATED_REDIRECT_DELAY_MS + 100);

    expect(goiToast.some((t) => t.loai === "error")).toBe(true);
    expect(cacLan(nhatKy, "href")).toEqual(["/login?force_login=true"]);
  });

  it("SK3: chế độ chuyển, CHƯA có me, kho X (7); sự kiện cho 7 ⇒ không đăng xuất", async () => {
    useAuthStore.setState({ user: X, isAuthenticated: true });
    rememberShownUser(7);
    await dung();

    await phat("user_deactivated", khoa(7));
    await choQua(USER_DEACTIVATED_REDIRECT_DELAY_MS + 100);

    expect(demDon.n).toBe(0);
    expect(cacLan(nhatKy, "href")).toEqual([]);
  });

  it("SK4 (ngoài luồng): không chế độ, kho 7, sự kiện cho 7 ⇒ như hôm nay (dọn + force_login)", async () => {
    useAuthStore.setState({ user: X, isAuthenticated: true });
    await dung();

    await phat("user_deactivated", khoa(7));
    await choQua(USER_DEACTIVATED_REDIRECT_DELAY_MS + 100);

    expect(demDon.n).toBe(1);
    expect(cacLan(nhatKy, "href")).toEqual(["/login?force_login=true"]);
  });
});

describe("consultation_reminder theo người mới", () => {
  it("SK5: chế độ chuyển, kho X, me Y; nhắc cho officer_id = 9 ⇒ toast nhắc hiện", async () => {
    useAuthStore.setState({ user: X, isAuthenticated: true });
    rememberShownUser(7);
    await dung(Y);

    await phat("consultation_reminder", {
      lead_id: 1,
      lead_name: "Thí sinh mẫu",
      lead_phone: "0900000000",
      officer_id: 9,
      scheduled_at: "2026-12-15T09:00:00Z",
      minutes_until: 15,
    });

    expect(goiToast.filter((t) => t.loai === "warning")).toHaveLength(1);
  });
});
