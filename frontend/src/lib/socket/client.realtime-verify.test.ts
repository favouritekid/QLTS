// @vitest-environment jsdom
/**
 * Gói C R15 / Codex C4 — XEN KẼ hai đường cắt socket.
 *
 * Backend (gói sửa lỗi) phát `realtime_suspended` rồi chờ cả nhóm; trong
 * khoảng đó một lượt revalidation có thể phát hiện phiên bị thu hồi và cắt
 * socket. Client không phân biệt được hai lần cắt ấy ⇒ đường tạm KHÔNG được bỏ
 * qua việc xác minh phiên: nó nối lại, và gọi ngay MỘT `GET /api/users/me`.
 *
 * Tệp này chạy CHUỖI THẬT phía client: `socketService` → `api` (axios instance
 * + interceptor thật) → `refreshAccessToken()` thật (nhật ký IndexedDB giả) →
 * `performSessionExpiredLogout`. Chỉ server là giả (MSW). Ba ca:
 *  (a) thông báo Redis rồi cắt, nhưng phiên THẬT SỰ đã bị thu hồi
 *      (me 401, refresh 401) ⇒ kết thúc ở `/login?force_login=true`;
 *  (b) thông báo + cắt, phiên còn sống (me 200) ⇒ không đăng xuất;
 *  (c) kiểm phiên trả 503 (Redis mất) ⇒ không đăng xuất, không bão request.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { http, HttpResponse } from "msw";

import { server } from "@/test/mocks/server";
import { installFakeIdb, removeWebLocks } from "@/lib/api/refresh-coordination/test-harness";

// Codex P-3 (rà phần chênh 11-12-2026): mỗi lần `io()` trả một socket giả MỚI —
// như socket.io-client thật. Mọi socket giả cùng ghi handler vào MỘT sổ
// `handlers` ⇒ `fire()` luôn tới socket do lần `io()` GẦN NHẤT dựng.
const handlers = vi.hoisted(() => ({} as Record<string, (...args: unknown[]) => void>));

vi.mock("socket.io-client", () => ({
  io: vi.fn(() => ({
    connected: false,
    on: vi.fn((event: string, h: (...args: unknown[]) => void) => {
      handlers[event] = h;
    }),
    emit: vi.fn(),
    disconnect: vi.fn(),
    connect: vi.fn(),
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

import { socketService, REALTIME_VERIFY_JITTER_MS, stopSessionVerifyChain } from "./client";
import { isApiLoggedOut, setApiLoggedOut } from "@/lib/api/session-flags";
import { refreshAccessToken } from "@/lib/api/refresh";
import { api } from "@/lib/api/client";

/**
 * Lượt 5 (R22): lần kiểm đầu chờ jitter ngẫu nhiên 0..`REALTIME_VERIFY_JITTER_MS`.
 * Tệp này cố ý KHÔNG cố định `Math.random` — MSW/interceptors dùng nó để sinh
 * mã request — nên chờ dư jitter + thời gian chạy chuỗi request.
 */
const CHO_TOI_DA_MS = REALTIME_VERIFY_JITTER_MS + 4000;

const assign = vi.fn();

/**
 * Mọi lần trang GÁN `window.location.href` (điều hướng cứng), theo thứ tự.
 *
 * 🔴 Vì sao không để `href: ""` như các tệp socket khác (CI 45910865836, lượt
 * 4: cả 4 ca đỏ, `dem.me = 0`): tệp này gửi request THẬT qua axios → XHR, và
 * lớp chặn XHR của MSW dựng URL bằng `new URL(url, location.href)`. Base rỗng
 * là base KHÔNG hợp lệ ⇒ `new URL` ném "Invalid base URL" ngay cả khi `url`
 * đã tuyệt đối ⇒ `xhr.open()` ném ⇒ axios reject ⇒ `verifySessionOnce()` nuốt
 * lỗi ⇒ request không bao giờ tới handler. Các tệp socket khác không gửi
 * request thật nên không gặp.
 *
 * Nên: `href` LUÔN đọc ra một URL tuyệt đối hợp lệ (trang đang đứng), còn lần
 * gán thì được GHI LẠI ở đây thay vì đổi giá trị đọc ra.
 */
const dieuHuong: string[] = [];
const TRANG_DANG_DUNG = "http://localhost:3000/leads";
const locationGia = {
  origin: "http://localhost:3000",
  protocol: "http:",
  host: "localhost:3000",
  hostname: "localhost",
  port: "3000",
  pathname: "/leads",
  search: "",
  hash: "",
  assign,
  replace: vi.fn(),
  reload: vi.fn(),
  toString: () => TRANG_DANG_DUNG,
  get href() {
    return TRANG_DANG_DUNG;
  },
  set href(value: string) {
    dieuHuong.push(value);
  },
};
let locationGoc: Location;

const dem = { me: 0, refresh: 0 };

function maychu(me: () => Response, refresh: () => Response) {
  server.use(
    http.get("*/api/users/me", () => {
      dem.me++;
      return me();
    }),
    http.post("*/api/auth/refresh", () => {
      dem.refresh++;
      return refresh();
    }),
  );
}

function fire(event: string, ...args: unknown[]) {
  const h = handlers[event];
  expect(h, `SocketService không đăng ký handler "${event}"`).toBeTypeOf("function");
  h(...args);
}

function catTam() {
  fire("realtime_suspended", { reason: "redis_unavailable" });
  fire("disconnect", "io server disconnect");
}

/** Chờ chuỗi request/interceptor/refresh chạy xong (thời gian thật, ngắn). */
async function choYen(ms = 300) {
  await new Promise((r) => setTimeout(r, ms));
}

beforeEach(() => {
  vi.clearAllMocks();
  dem.me = 0;
  dem.refresh = 0;
  setApiLoggedOut(false);
  window.localStorage.clear();
  installFakeIdb();
  removeWebLocks();
  document.cookie = "csrf_token=gen-a; path=/";
  for (const k of Object.keys(handlers)) delete handlers[k];
  dieuHuong.length = 0;
  locationGoc = window.location;
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: locationGia,
  });
  // Tự kiểm của chính khung test: base phải dựng được URL, nếu không mọi ca
  // dưới đây lại đỏ vì request chết trước khi ra mạng (đúng lỗi CI lượt 4).
  expect(() => new URL("/api/users/me", window.location.href)).not.toThrow();
  socketService.connect();
  fire("connect");
});

afterEach(() => {
  // R29: chuỗi kiểm phiên không chết theo disconnect() — dừng tường minh.
  stopSessionVerifyChain();
  socketService.disconnect();
  setApiLoggedOut(false);
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: locationGoc,
  });
});

describe("R15 — xen kẽ hai đường cắt", () => {
  it("(a) thông báo Redis rồi cắt, nhưng phiên ĐÃ thu hồi ⇒ kết thúc ở force_login", async () => {
    maychu(
      () => HttpResponse.json({ detail: "Could not validate credentials", error_code: "INVALID_TOKEN" }, { status: 401 }),
      () => HttpResponse.json({ detail: "Session revoked" }, { status: 401 }),
    );

    catTam();
    // Ngay lúc cắt: đường tạm, chưa đăng xuất gì.
    expect(isApiLoggedOut()).toBe(false);
    expect(assign).not.toHaveBeenCalled();

    await vi.waitFor(() => expect(dieuHuong.length).toBeGreaterThan(0), { timeout: CHO_TOI_DA_MS });

    expect(dieuHuong).toEqual([
      "/login?force_login=true&reason=session_expired&redirect=%2Fleads",
    ]);
    expect(isApiLoggedOut()).toBe(true);
    expect(authStore.logout).toHaveBeenCalledTimes(1);
    expect(dem.me).toBe(1);
    expect(dem.refresh).toBe(1);
  });

  it("(b) thông báo + cắt, phiên CÒN sống ⇒ không đăng xuất, không refresh", async () => {
    maychu(
      () => HttpResponse.json({ id: 1, username: "officer1" }),
      () => HttpResponse.json({}, { status: 500 }),
    );

    catTam();
    await vi.waitFor(() => expect(dem.me).toBe(1), { timeout: CHO_TOI_DA_MS });
    await choYen();

    expect(dem.refresh).toBe(0);
    expect(isApiLoggedOut()).toBe(false);
    expect(dieuHuong).toEqual([]);
    expect(assign).not.toHaveBeenCalled();
    expect(authStore.logout).not.toHaveBeenCalled();
  });

  it("(c) kiểm phiên trả 503 (Redis mất) ⇒ không đăng xuất, đúng MỘT request", async () => {
    maychu(
      () => HttpResponse.json({ error_code: "AUTH_STATE_UNAVAILABLE" }, { status: 503 }),
      () => HttpResponse.json({}, { status: 500 }),
    );

    catTam();
    await vi.waitFor(() => expect(dem.me).toBe(1), { timeout: CHO_TOI_DA_MS });
    await choYen(500);

    expect(dem.me).toBe(1);
    expect(dem.refresh).toBe(0);
    expect(isApiLoggedOut()).toBe(false);
    expect(dieuHuong).toEqual([]);
    expect(authStore.logout).not.toHaveBeenCalled();
  });

  it("(c2) me 401 nhưng refresh cũng hỏng tạm vì Redis (503) ⇒ giữ phiên, không bão", async () => {
    maychu(
      () => HttpResponse.json({ error_code: "INVALID_TOKEN" }, { status: 401 }),
      () => HttpResponse.json({ error_code: "AUTH_STATE_UNAVAILABLE" }, { status: 503 }),
    );

    catTam();
    await vi.waitFor(() => expect(dem.refresh).toBe(1), { timeout: CHO_TOI_DA_MS });
    await choYen(500);

    expect(dem.me).toBe(1);
    expect(dem.refresh).toBe(1);
    expect(isApiLoggedOut()).toBe(false);
    expect(dieuHuong).toEqual([]);
    expect(authStore.logout).not.toHaveBeenCalled();
  });

  /**
   * R18 / Codex R2 — ĐÚNG kịch bản Codex nêu.
   *
   * 1. Refresh vừa THÀNH CÔNG (POST thật, cookie sang thế hệ mới) ⇒ nhật ký có
   *    bằng chứng `success` còn tươi.
   * 2. Phiên bị thu hồi ngay sau đó (máy chủ giả: `/me` luôn 401).
   * 3. Thông báo Redis + cắt ⇒ đường tạm kiểm `/me` ⇒ 401 ⇒ interceptor gọi
   *    refresh ⇒ refresh DÙNG LẠI bằng chứng còn tươi, KHÔNG POST ⇒ gửi lại
   *    `/me` ⇒ vẫn 401 ⇒ `_retry = true` nên interceptor không xử lý lần hai.
   * Trước bản vá R18, lỗi đó bị nuốt ⇒ không đăng xuất. Nay ⇒ `force_login`.
   */
  it("(d) Codex R2: refresh vừa thành công, phiên bị thu hồi, /me vẫn 401 sau khi gửi lại ⇒ force_login", async () => {
    maychu(
      () => HttpResponse.json({ error_code: "INVALID_TOKEN" }, { status: 401 }),
      () => {
        document.cookie = "csrf_token=gen-b; path=/";
        return HttpResponse.json({});
      },
    );

    // Bước 1: một lần refresh thành công thật (POST 1).
    await refreshAccessToken();
    expect(dem.refresh).toBe(1);

    // Bước 2–3.
    catTam();
    expect(dieuHuong).toEqual([]);

    await vi.waitFor(() => expect(dieuHuong.length).toBeGreaterThan(0), {
      timeout: CHO_TOI_DA_MS,
    });

    expect(dieuHuong).toEqual([
      "/login?force_login=true&reason=session_expired&redirect=%2Fleads",
    ]);
    // Refresh KHÔNG POST lần hai — đúng nhánh dùng lại bằng chứng của Codex.
    expect(dem.refresh).toBe(1);
    // `/me` gốc + lần gửi lại sau refresh.
    expect(dem.me).toBe(2);
    expect(isApiLoggedOut()).toBe(true);
    expect(authStore.logout).toHaveBeenCalledTimes(1);
  });
});

/**
 * Gói C R27 (owner 27-11-2026, Codex Q4) — request NGHIỆP VỤ vẫn 401 sau khi
 * interceptor đã refresh + gửi lại. Cùng chuỗi thật như trên (axios + interceptor
 * + refresh + nhật ký giả), `location.href` hợp lệ (bài học lượt 4b).
 *
 * Trước bản vá: lỗi chỉ tới caller, không ai điều hướng. Nay ⇒ dọn state +
 * `/login?reauth=true` (GIỮ refresh token — không `force_login`), một lần.
 */
describe("R27 — request nghiệp vụ 401 sau refresh + gửi lại ⇒ reauth", () => {
  const demNghiepVu = { lan: 0 };

  function mayChuNghiepVu() {
    demNghiepVu.lan = 0;
    server.use(
      http.get("*/api/admissions/611", () => {
        demNghiepVu.lan++;
        return HttpResponse.json({ error_code: "INVALID_TOKEN" }, { status: 401 });
      }),
      http.get("*/api/leads", () => {
        demNghiepVu.lan++;
        return HttpResponse.json({ error_code: "INVALID_TOKEN" }, { status: 401 });
      }),
      http.post("*/api/auth/refresh", () => {
        dem.refresh++;
        document.cookie = "csrf_token=gen-b; path=/";
        return HttpResponse.json({});
      }),
    );
  }

  it("(e) refresh vừa thành công, request nghiệp vụ vẫn 401 sau gửi lại ⇒ /login?reauth=true, KHÔNG force_login", async () => {
    mayChuNghiepVu();
    await refreshAccessToken();
    expect(dem.refresh).toBe(1);

    const loi = await api.get("/api/admissions/611").catch((e: unknown) => e);

    expect((loi as { response?: { status?: number } }).response?.status).toBe(401);
    expect(dieuHuong).toEqual([
      "/login?reauth=true&reason=session_expired&redirect=%2Fleads",
    ]);
    expect(isApiLoggedOut()).toBe(true);
    expect(authStore.logout).toHaveBeenCalledTimes(1);
    // Dùng lại bằng chứng refresh còn tươi: không POST lần hai; request gốc + gửi lại.
    expect(dem.refresh).toBe(1);
    expect(demNghiepVu.lan).toBe(2);
  });

  it("(f) hai request nghiệp vụ cùng hỏng ⇒ chỉ MỘT lần điều hướng reauth", async () => {
    mayChuNghiepVu();
    await refreshAccessToken();

    await Promise.allSettled([api.get("/api/admissions/611"), api.get("/api/leads")]);

    expect(dieuHuong).toEqual([
      "/login?reauth=true&reason=session_expired&redirect=%2Fleads",
    ]);
    expect(authStore.logout).toHaveBeenCalledTimes(1);
  });
});
