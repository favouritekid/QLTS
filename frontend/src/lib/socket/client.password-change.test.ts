// @vitest-environment jsdom
/**
 * F128/F131 — socket bị server cắt vì phải đổi mật khẩu.
 *
 * Server gửi `password_change_required` NGAY TRƯỚC lệnh cắt (cùng websocket).
 * Lần "io server disconnect" sau đó KHÔNG được xoá auth store (người dùng sẽ
 * phải tự F5 mới dùng được form); mọi lần server cắt KHÁC đi `/session-refresh`
 * (gói C §6.3, 26-11-2026 — trước đó là `store.logout()`).
 * Chạy đúng các handler mà `SocketService` đăng ký lên socket.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

// Codex P-3 (rà phần chênh 11-12-2026): mỗi lần `io()` trả một socket giả MỚI —
// như socket.io-client thật. Mọi socket giả cùng ghi handler vào MỘT sổ
// `handlers` ⇒ `fire()` luôn tới socket do lần `io()` GẦN NHẤT dựng.
const handlers = vi.hoisted(() => ({} as Record<string, (...args: unknown[]) => void>));

vi.mock("socket.io-client", () => ({
  io: vi.fn(() => ({
    connected: true,
    on: vi.fn((event: string, h: (...args: unknown[]) => void) => {
      handlers[event] = h;
    }),
    emit: vi.fn(),
    disconnect: vi.fn(),
    io: { opts: {} as Record<string, unknown> },
  })),
}));

const authStore = vi.hoisted(() => ({ logout: vi.fn() }));
vi.mock("@/lib/stores/auth.store", () => ({
  useAuthStore: { getState: () => authStore },
}));

vi.mock("sonner", () => ({
  toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

import { socketService } from "./client";
import { isLeavingByForce, setApiLoggedOut } from "@/lib/api/session-flags";

const assign = vi.fn();

function at(pathname: string) {
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: { pathname, search: "", href: "", assign },
  });
}

function fire(event: string, ...args: unknown[]) {
  const h = handlers[event];
  expect(h, `SocketService không đăng ký handler "${event}"`).toBeTypeOf("function");
  h(...args);
}

beforeEach(() => {
  vi.clearAllMocks();
  // Lần cắt không báo trước nay bật cờ chặn request THẬT — dọn giữa các ca.
  setApiLoggedOut(false);
  Reflect.deleteProperty(window, "__qlts_leaving_by_force");
  for (const k of Object.keys(handlers)) delete handlers[k];
  at("/leads");
  socketService.connect();
});

afterEach(() => {
  socketService.disconnect();
});

describe("SocketService — cắt vì phải đổi mật khẩu", () => {
  it("báo trước rồi cắt ⇒ KHÔNG đăng xuất, tới form", () => {
    fire("password_change_required");
    fire("disconnect", "io server disconnect");

    expect(authStore.logout).not.toHaveBeenCalled();
    expect(assign).toHaveBeenCalledWith("/settings?forced=true");
    expect(isLeavingByForce()).toBe(true);
  });

  // Gói C §6.3 (owner R6, 26-11-2026): server cắt KHÔNG báo trước nay đi
  // `/session-refresh` (chặn request, không xoá store) thay vì `store.logout()`
  // — chi tiết ở `client.server-cut.test.ts`. Ở đây chỉ còn giữ phần thuộc về
  // cờ đổi-mật-khẩu: cắt không báo trước thì KHÔNG đi form.
  it("server cắt KHÔNG báo trước ⇒ sang /session-refresh, không tới form", () => {
    fire("disconnect", "io server disconnect");

    expect(assign).toHaveBeenCalledTimes(1);
    expect(String(assign.mock.calls[0][0])).toMatch(/^\/session-refresh/);
    expect(assign).not.toHaveBeenCalledWith("/settings?forced=true");
  });

  it("cờ chỉ dành cho đúng lần cắt đã báo: kết nối lại thì một lần cắt sau KHÔNG bị nuốt", () => {
    fire("password_change_required");
    fire("connect");
    assign.mockClear();
    fire("disconnect", "io server disconnect");

    expect(assign).toHaveBeenCalledTimes(1);
    expect(String(assign.mock.calls[0][0])).toMatch(/^\/session-refresh/);
  });

  it("đang ở /settings ⇒ không tải lại trang", () => {
    at("/settings");

    fire("password_change_required");
    fire("disconnect", "io server disconnect");

    expect(assign).not.toHaveBeenCalled();
    expect(isLeavingByForce()).toBe(false);
    expect(authStore.logout).not.toHaveBeenCalled();
  });
});
