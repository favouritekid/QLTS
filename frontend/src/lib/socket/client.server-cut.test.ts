// @vitest-environment jsdom
/**
 * Gói C §6.3 (owner R6, 26-11-2026) — server cắt socket KHÔNG báo trước lý do.
 *
 * Trước bản vá: `store.logout()` trần — cờ chặn request tắt, trang không rời,
 * người dùng đứng trên một trang đã mất danh tính mà request vẫn đi.
 *
 * Nay: chặn request ngay + sang `/session-refresh` (kèm return-url) để một lần
 * refresh thật phân loại; KHÔNG BAO GIỜ `force_login` (lần cắt có thể chỉ là
 * worker suy giảm / Redis chập), và KHÔNG xoá store (đường refresh-thành-công
 * cần `user`).
 *
 * Mỗi ca chỉ vi phạm MỘT bất biến. Ca "không phải server cắt" chứng minh phép
 * điều hướng không nổ với mọi lý do ngắt kết nối.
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
import { isApiLoggedOut, setApiLoggedOut } from "@/lib/api/session-flags";

const assign = vi.fn();
const locationGia = { pathname: "/admissions/611", search: "?tab=hoc-phi", href: "", assign };

function fire(event: string, ...args: unknown[]) {
  const h = handlers[event];
  expect(h, `SocketService không đăng ký handler "${event}"`).toBeTypeOf("function");
  h(...args);
}

function dat(pathname: string, search = "") {
  locationGia.pathname = pathname;
  locationGia.search = search;
}

beforeEach(() => {
  vi.clearAllMocks();
  setApiLoggedOut(false);
  for (const k of Object.keys(handlers)) delete handlers[k];
  dat("/admissions/611", "?tab=hoc-phi");
  locationGia.href = "";
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: locationGia,
  });
  socketService.connect();
});

afterEach(() => {
  socketService.disconnect();
  setApiLoggedOut(false);
});

describe("server cắt không báo trước ⇒ /session-refresh (§6.3)", () => {
  it("chặn request NGAY", () => {
    fire("disconnect", "io server disconnect");

    expect(isApiLoggedOut()).toBe(true);
  });

  it("sang /session-refresh kèm return-url của trang đang đứng", () => {
    fire("disconnect", "io server disconnect");

    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith(
      "/session-refresh?redirect=%2Fadmissions%2F611%3Ftab%3Dhoc-phi",
    );
  });

  it("KHÔNG BAO GIỜ force_login (lần cắt có thể chỉ là Redis chập)", () => {
    fire("disconnect", "io server disconnect");

    const dich = [...assign.mock.calls.map((c) => String(c[0])), locationGia.href];
    for (const d of dich) expect(d).not.toContain("force_login");
    expect(locationGia.href).toBe("");
  });

  it("KHÔNG xoá store: refresh thành công phải quay lại một trang còn danh tính", () => {
    fire("disconnect", "io server disconnect");

    expect(authStore.logout).not.toHaveBeenCalled();
  });

  it("return-url không hợp lệ ⇒ bỏ redirect, vẫn sang /session-refresh", () => {
    // `isValidRedirect` từ chối chính `/session-refresh` làm return-url (vòng lặp).
    dat("/session-refresh");

    fire("disconnect", "io server disconnect");

    expect(assign).toHaveBeenCalledWith("/session-refresh");
  });
});

describe("KHÔNG phải server cắt ⇒ không làm gì", () => {
  it.each(["io client disconnect", "transport close", "transport error", "ping timeout"])(
    "%s → không chặn request, không điều hướng, không xoá store",
    (reason) => {
      fire("disconnect", reason);

      expect(isApiLoggedOut()).toBe(false);
      expect(assign).not.toHaveBeenCalled();
      expect(locationGia.href).toBe("");
      expect(authStore.logout).not.toHaveBeenCalled();
    },
  );

  it("cắt vì phải đổi mật khẩu (đã báo trước) → tới form, không /session-refresh", () => {
    fire("password_change_required");
    fire("disconnect", "io server disconnect");

    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith("/settings?forced=true");
    expect(isApiLoggedOut()).toBe(false);
  });
});
