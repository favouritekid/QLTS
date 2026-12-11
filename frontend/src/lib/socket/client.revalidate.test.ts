// @vitest-environment jsdom
/**
 * Gói C §6.1 (owner R6, 26-11-2026) — `revalidate_auth` từ chối.
 *
 * Trước bản vá, MỌI lời từ chối (trừ đổi mật khẩu) đều `store.logout()` trần
 * (cờ chặn request tắt) rồi về `/login?reason=session_expired` — không
 * `force_login`, nên proxy thấy `access_token` còn hạn và đẩy ngược về
 * dashboard (F127).
 *
 * Luật mới, mỗi LỚP lý do một bộ ca:
 *  - chứng minh phiên chết (`Session revoked`, `User session invalidated`)
 *    ⇒ dọn state + `force_login`;
 *  - mọi lý do khác, kể cả lạ / thiếu ⇒ dọn state + `reauth` (GIỮ
 *    refresh_token), không bao giờ `force_login`;
 *  - realtime tạm hỏng (`Realtime temporarily unavailable`) ⇒ KHÔNG đăng xuất,
 *    chỉ cho socket thử lại.
 *
 * Đi qua ĐÚNG callback mà `SocketService` gửi kèm `emit("revalidate_auth")` —
 * không gọi thẳng bộ phân loại — để canh cả chỗ nối (CLAUDE.md §10).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

// Codex P-3 (rà phần chênh 11-12-2026): mỗi lần `io()` trả một socket giả MỚI —
// như socket.io-client thật (namespace đã có ⇒ Manager mới). Một đối tượng dùng
// chung qua mọi ca sẽ mang dấu "cố ý đóng" của `afterEach` sang ca sau. Mọi
// socket giả cùng ghi handler vào MỘT sổ `handlers` ⇒ `fire()` luôn tới socket
// do lần `io()` GẦN NHẤT dựng.
const gia = vi.hoisted(() => {
  const handlers = {} as Record<string, (...args: unknown[]) => void>;
  function tao() {
    return {
      connected: true,
      on: vi.fn((event: string, h: (...args: unknown[]) => void) => {
        handlers[event] = h;
      }),
      emit: vi.fn(),
      disconnect: vi.fn(),
      connect: vi.fn(),
      io: { opts: {} as Record<string, unknown> },
    };
  }
  return { handlers, tao, moiNhat: null as ReturnType<typeof tao> | null };
});
const handlers = gia.handlers;

vi.mock("socket.io-client", () => ({
  io: vi.fn(() => {
    const s = gia.tao();
    gia.moiNhat = s;
    return s;
  }),
}));

type SocketGia = ReturnType<typeof gia.tao>;
/** Socket giả của ca đang chạy (do `socketService.connect()` trong `beforeEach` dựng). */
let fakeSocket: SocketGia;

const authStore = vi.hoisted(() => ({ logout: vi.fn() }));
vi.mock("@/lib/stores/auth.store", () => ({
  useAuthStore: { getState: () => authStore },
}));

const toastError = vi.hoisted(() => vi.fn());
vi.mock("sonner", () => ({
  toast: { error: toastError, success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

import { io } from "socket.io-client";
import {
  socketService,
  classifyRevalidationRefusal,
  SOCKET_DEAD_SESSION_REASONS,
  SOCKET_TRANSIENT_REASONS,
} from "./client";
import { PASSWORD_CHANGE_REQUIRED_SOCKET_REASON } from "@/lib/auth/forced-password-change";
import { isApiLoggedOut, setApiLoggedOut } from "@/lib/api/session-flags";

const REVALIDATE_INTERVAL_MS = 15 * 60 * 1000;
const assign = vi.fn();
const locationGia = { pathname: "/leads", search: "?trang=2", href: "", assign };

function fire(event: string, ...args: unknown[]) {
  const h = handlers[event];
  expect(h, `SocketService không đăng ký handler "${event}"`).toBeTypeOf("function");
  h(...args);
}

/** Chạy tới lượt revalidate đầu tiên và trả lời bằng `response`. */
function traLoiRevalidate(response: { valid: boolean; reason?: string }) {
  fire("connect");
  vi.advanceTimersByTime(REVALIDATE_INTERVAL_MS);
  const luot = fakeSocket.emit.mock.calls.filter(([event]) => event === "revalidate_auth");
  expect(luot, "không có lượt revalidate_auth nào được phát").toHaveLength(1);
  const callback = luot[0][1] as (r: { valid: boolean; reason?: string }) => void;
  callback(response);
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers();
  setApiLoggedOut(false);
  for (const k of Object.keys(handlers)) delete handlers[k];
  gia.moiNhat = null;
  locationGia.href = "";
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: locationGia,
  });
  socketService.connect();
  expect(gia.moiNhat, "socketService.connect() phải dựng một socket MỚI").not.toBeNull();
  fakeSocket = gia.moiNhat!;
});

afterEach(() => {
  socketService.disconnect();
  vi.useRealTimers();
  setApiLoggedOut(false);
});

describe("revalidate_auth — lý do CHỨNG MINH phiên chết ⇒ force_login", () => {
  it.each(["Session revoked", "User session invalidated"])(
    "%s → chặn request + dọn store + /login?force_login=true kèm return-url",
    (reason) => {
      traLoiRevalidate({ valid: false, reason });

      expect(isApiLoggedOut()).toBe(true);
      expect(authStore.logout).toHaveBeenCalledTimes(1);
      expect(locationGia.href).toBe(
        "/login?force_login=true&reason=session_expired&redirect=%2Fleads%3Ftrang%3D2",
      );
    },
  );
});

describe("revalidate_auth — mọi lý do KHÁC ⇒ reauth, KHÔNG BAO GIỜ force_login", () => {
  it.each<[string, string | undefined]>([
    ["Auth state unavailable (Redis không trả lời)", "Auth state unavailable"],
    ["Validation error (lỗi DB / ngoại lệ)", "Validation error"],
    ["No session", "No session"],
    ["Invalid session", "Invalid session"],
    ["lý do lạ backend mới thêm", "Some future reason"],
    ["thiếu lý do", undefined],
  ])("%s → chặn request + dọn store + /login?reauth=true", (_label, reason) => {
    traLoiRevalidate({ valid: false, reason });

    expect(isApiLoggedOut()).toBe(true);
    expect(authStore.logout).toHaveBeenCalledTimes(1);
    const url = new URL(locationGia.href, "https://qlts.example");
    expect(url.pathname).toBe("/login");
    expect(url.searchParams.get("reauth")).toBe("true");
    expect(url.searchParams.has("force_login")).toBe(false);
    expect(url.searchParams.get("redirect")).toBe("/leads?trang=2");
  });
});

describe("revalidate_auth — realtime tạm hỏng ⇒ KHÔNG đăng xuất", () => {
  it("Realtime temporarily unavailable → giữ phiên, không điều hướng, socket thử lại", () => {
    traLoiRevalidate({ valid: false, reason: "Realtime temporarily unavailable" });

    expect(authStore.logout).not.toHaveBeenCalled();
    expect(isApiLoggedOut()).toBe(false);
    expect(locationGia.href).toBe("");
    expect(assign).not.toHaveBeenCalled();
    expect(toastError).not.toHaveBeenCalled();

    // Lượt 3 (R10): thử lại bằng CHÍNH socket hiện có (`socket.connect()`),
    // không dựng socket mới — SocketHandler đã gắn listener lên đối tượng này.
    expect(fakeSocket.connect).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1000);
    expect(fakeSocket.connect).toHaveBeenCalledTimes(1);
    expect(io).toHaveBeenCalledTimes(1);
  });

  it("bắt tay bị từ chối với cùng lý do (connect_error) → cũng không đăng xuất", () => {
    fire("connect_error", new Error("Realtime temporarily unavailable"));

    expect(authStore.logout).not.toHaveBeenCalled();
    expect(isApiLoggedOut()).toBe(false);
    expect(locationGia.href).toBe("");
    expect(assign).not.toHaveBeenCalled();
    // Lượt 3 (R10): và tự thử lại — socket.io không tự nối lại khi bị server
    // từ chối bắt tay.
    vi.advanceTimersByTime(1000);
    expect(fakeSocket.connect).toHaveBeenCalledTimes(1);
  });
});

describe("revalidate_auth — đổi mật khẩu và ca hợp lệ không đổi", () => {
  it("password change → tới form, không đăng xuất", () => {
    traLoiRevalidate({ valid: false, reason: PASSWORD_CHANGE_REQUIRED_SOCKET_REASON });

    expect(authStore.logout).not.toHaveBeenCalled();
    expect(isApiLoggedOut()).toBe(false);
    expect(assign).toHaveBeenCalledWith("/settings?forced=true");
  });

  it("valid: true → không làm gì", () => {
    traLoiRevalidate({ valid: true });

    expect(authStore.logout).not.toHaveBeenCalled();
    expect(isApiLoggedOut()).toBe(false);
    expect(locationGia.href).toBe("");
  });
});

describe("classifyRevalidationRefusal — bảng phân loại", () => {
  it("chỉ ĐÚNG hai lý do được force_login", () => {
    expect([...SOCKET_DEAD_SESSION_REASONS].sort()).toEqual([
      "Session revoked",
      "User session invalidated",
    ]);
    expect([...SOCKET_TRANSIENT_REASONS]).toEqual(["Realtime temporarily unavailable"]);
  });

  it.each<[string | undefined, string]>([
    ["Session revoked", "force-login"],
    ["User session invalidated", "force-login"],
    ["Realtime temporarily unavailable", "retry"],
    ["Auth state unavailable", "reauth"],
    ["Validation error", "reauth"],
    ["No session", "reauth"],
    ["Invalid session", "reauth"],
    // Gần giống nhưng KHÁC chữ: phải rơi về mặc định, không được khớp lỏng.
    ["session revoked", "reauth"],
    ["Session revoked ", "reauth"],
    [undefined, "reauth"],
  ])("%s → %s", (reason, expected) => {
    expect(classifyRevalidationRefusal(reason)).toBe(expected);
  });
});
