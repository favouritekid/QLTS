// @vitest-environment jsdom
/**
 * Gói socket sau đăng nhập (11-12-2026), kế hoạch bản 3 — PHẦN B (B1–B7), ca H.
 *
 * Máy chủ TỪ CHỐI bắt tay (`CONNECT_ERROR` ⇒ socket.io `destroy()` ⇒
 * `active === false`) thì socket.io không bao giờ tự thử lại. Phần B cho ĐÚNG
 * đối tượng socket ấy thử lại, có giới hạn:
 *  - một lần, 1–4 s sau lần từ chối đầu;
 *  - sau đó tối đa MỘT lần cho mỗi thông báo "làm mới hoàn tất" hợp lệ;
 *  - nối lại CHÍNH đối tượng cũ (listener `SocketHandler` còn nguyên);
 *  - CHỈ hẹn giờ được nối (P-6 / NỢ-SK-3): `connect()`, thông báo hoàn tất,
 *    `focus`, `visibilitychange` chỉ hẹn giờ (nếu chưa có hẹn), không thử ngay;
 *  - không bao giờ cho socket bị CỐ Ý đóng, cho phiên đã đổi, cho tab đã đăng
 *    xuất; không bao giờ đăng xuất / chuyển trang vì một `connect_error`.
 *
 * Khung: `io()` trả một socket giả RIÊNG cho mỗi lần gọi, có cờ `active`. Mỗi ca
 * đếm HAI số: số lần `connect()` trên đối tượng CŨ và số lần `io()`. Mặc định
 * tab chưa đăng xuất (`isApiLoggedOut() === false`).
 *
 * Mỗi ca canh MỘT bất biến. Module nạp MỚI mỗi ca (`vi.resetModules`) để trạng
 * thái của `refresh-completion` (thông báo gần nhất) không rò giữa các ca.
 *
 * Ca K (Codex rà mã 11-12-2026, S-2 / S-1): hẹn giờ R10 (`scheduleRealtimeRetry`)
 * chỉ nối ĐÚNG đối tượng đã gặp lỗi / bị cắt, và kiểm lại phiên, đăng xuất,
 * trang buộc đổi mật khẩu, lý do đóng NGAY trước khi nối; lỗi của socket CŨ
 * không chạm socket mới; dấu phiên gốc chụp NGAY TRƯỚC `io()`.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import type { Mock } from "vitest";

import { FORCED_PASSWORD_CHANGE_PATH } from "@/lib/auth/forced-password-change";

type Handler = (...args: unknown[]) => void;

/** Socket giả: đủ phần `SocketService` dùng, cộng `fire` để test phát sự kiện. */
interface SocketGia {
  connected: boolean;
  active: boolean;
  id: string;
  io: { opts: Record<string, unknown> };
  on: Mock;
  off: Mock;
  emit: Mock;
  onAny: Mock;
  offAny: Mock;
  connect: Mock;
  disconnect: Mock;
  fire: (event: string, ...args: unknown[]) => void;
}

const kho = vi.hoisted(() => {
  type H = (...args: unknown[]) => void;
  const sockets: SocketGia[] = [];
  // K10: việc chạy NGAY TRONG lời gọi `io()` kế tiếp (trước khi nó trả về), một lần.
  const viec = { trongIo: null as (() => void) | null };
  function tao(): SocketGia {
    const trongIo = viec.trongIo;
    viec.trongIo = null;
    trongIo?.();
    const own = new Map<string, H[]>();
    const s: SocketGia = {
      connected: false,
      // socket.io: `io()` tự mở ⇒ `active` true ngay (đang bắt tay).
      active: true,
      id: `socket-gia-${sockets.length + 1}`,
      io: { opts: {} as Record<string, unknown> },
      on: vi.fn((event: string, h: H) => {
        own.set(event, [...(own.get(event) ?? []), h]);
      }),
      off: vi.fn((event: string, h?: H) => {
        if (!h) own.delete(event);
        else own.set(event, (own.get(event) ?? []).filter((x) => x !== h));
      }),
      emit: vi.fn(),
      onAny: vi.fn(),
      offAny: vi.fn(),
      // socket.io: `connect()` đăng ký lại ⇒ `active` true (đang bắt tay).
      connect: vi.fn(() => {
        s.active = true;
      }),
      disconnect: vi.fn(() => {
        s.active = false;
        s.connected = false;
      }),
      fire(event: string, ...args: unknown[]) {
        for (const h of [...(own.get(event) ?? [])]) h(...args);
      },
    };
    sockets.push(s);
    return s;
  }
  return { sockets, tao, viec };
});
vi.mock("socket.io-client", () => ({ io: vi.fn(() => kho.tao()) }));

const authStore = vi.hoisted(() => ({ logout: vi.fn() }));
vi.mock("@/lib/stores/auth.store", () => ({
  useAuthStore: { getState: () => authStore },
}));

const toastError = vi.hoisted(() => vi.fn());
vi.mock("sonner", () => ({
  toast: { error: toastError, success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

// Chuỗi kiểm phiên (sau cắt tạm) đi qua `api` thường — ở đây chỉ cần nó không
// chạm mạng.
const apiGet = vi.hoisted(() => vi.fn(() => Promise.resolve({ data: {} })));
vi.mock("@/lib/api/client", () => ({
  api: { get: apiGet },
  SKIP_REPLAY_REAUTH: "qltsSkipReplayReauth",
}));

// "Đang có lần làm mới bay" (B5 bước 6): ca H10 tự cầm promise ấy; mọi ca
// khác dùng bản thật.
const dieuKhien = vi.hoisted(() => ({ refreshDangBay: null as Promise<void> | null }));
vi.mock("@/lib/api/refresh", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/api/refresh")>();
  return {
    ...actual,
    getRefreshInFlight: () => dieuKhien.refreshDangBay ?? actual.getRefreshInFlight(),
  };
});

type ClientModule = typeof import("./client");
type FlagsModule = typeof import("@/lib/api/session-flags");
type CompletionModule = typeof import("@/lib/api/refresh-completion");

let m: ClientModule;
let sf: FlagsModule;
let rc: CompletionModule;

const LY_DO_TU_CHOI = "Connection refused by server";
const KHOA_HOAN_TAT = "qlts_refresh_completed";
const NAM_PHUT = 5 * 60_000;
const REVALIDATE_INTERVAL_MS = 15 * 60_000;

const assign = vi.fn();
const dieuHuong: string[] = [];
const locationGia = {
  pathname: "/leads",
  search: "",
  assign,
  replace: vi.fn(),
  get href() {
    return "http://localhost:3000/leads";
  },
  set href(value: string) {
    dieuHuong.push(value);
  },
};

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
}

/** Socket do lần `io()` đầu (trong `beforeEach`) dựng — "đối tượng CŨ". */
function socketCu() {
  const s = kho.sockets[0];
  expect(s, "chưa có socket nào được dựng").toBeDefined();
  return s;
}

function soLanNoiLai(s = socketCu()): number {
  return s.connect.mock.calls.length;
}

function soLanIo(): number {
  return kho.sockets.length;
}

/** Máy chủ từ chối bắt tay: socket.io `destroy()` ⇒ `active` false, rồi `connect_error`. */
function tuChoi(s = socketCu()) {
  s.active = false;
  s.connected = false;
  s.fire("connect_error", new Error(LY_DO_TU_CHOI));
}

/** Bắt tay thành công. */
function noiDuoc(s = socketCu()) {
  s.active = true;
  s.connected = true;
  s.fire("connect");
}

/** Lần từ chối đầu rồi tới hết khoảng 1–4 s ⇒ lần thử đầu đã chạy. */
function tuChoiRoiThuLanDau() {
  tuChoi();
  vi.advanceTimersByTime(m.HANDSHAKE_FIRST_RETRY_MIN_MS + m.HANDSHAKE_FIRST_RETRY_SPREAD_MS);
  expect(soLanNoiLai(), "lần thử đầu phải chạy").toBe(1);
}

/** Các tín hiệu KHÔNG được tự cấp lượt: `connect()` của dashboard, `focus`, `visibilitychange`. */
function danhThuc() {
  m.socket.connect();
  window.dispatchEvent(new Event("focus"));
  document.dispatchEvent(new Event("visibilitychange"));
}

/**
 * Đánh thức rồi tua 5 phút: tín hiệu chỉ HẸN giờ (B5 bước 5b), nên một lượt
 * cấp sai chỉ lộ ra khi hẹn giờ ấy đã chạy.
 */
function danhThucRoiCho() {
  danhThuc();
  vi.advanceTimersByTime(NAM_PHUT);
}

/** Thông báo hoàn tất do TAB KHÁC ghi (sự kiện `storage`). */
function hoanTatTuTabKhac(id: string, epoch: string | null) {
  window.dispatchEvent(
    new StorageEvent("storage", {
      key: KHOA_HOAN_TAT,
      newValue: JSON.stringify({ i: id, e: epoch, t: Date.now() }),
    }),
  );
}

function kyNguyenHienTai(): string {
  const e = sf.readLoginEpoch();
  if (e === null) throw new Error("chưa có kỷ nguyên đăng nhập");
  return e;
}

async function xaMicrotask() {
  for (let i = 0; i < 20; i++) await Promise.resolve();
}

function treo() {
  let tra!: () => void;
  const promise = new Promise<void>((r) => (tra = r));
  return { promise, tra };
}

beforeEach(async () => {
  kho.sockets.length = 0;
  kho.viec.trongIo = null;
  dieuKhien.refreshDangBay = null;
  dieuHuong.length = 0;
  locationGia.pathname = "/leads";
  window.localStorage.clear();
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: locationGia,
  });
  setVisibility("visible");

  vi.resetModules();
  sf = await import("@/lib/api/session-flags");
  rc = await import("@/lib/api/refresh-completion");
  m = await import("./client");

  sf.setApiLoggedOut(false);
  sf.writeNewLoginEpoch(1);
  sf.markAuthenticatedSession();

  vi.useFakeTimers();
  // Mở socket (dấu phiên của nó chụp TẠI ĐÂY — B1).
  m.socketService.connect();
  expect(soLanIo()).toBe(1);
});

afterEach(() => {
  m.stopSessionVerifyChain();
  m.socketService.disconnect();
  vi.useRealTimers();
  sf.setApiLoggedOut(false);
  setVisibility("visible");
});

describe("H — lần từ chối ĐẦU", () => {
  it("H1: từ chối, active=false ⇒ sau 1–4 s đúng MỘT lần nối lại CHÍNH đối tượng cũ; io() vẫn 1", () => {
    tuChoi();

    vi.advanceTimersByTime(m.HANDSHAKE_FIRST_RETRY_MIN_MS - 1);
    expect(soLanNoiLai()).toBe(0);
    vi.advanceTimersByTime(m.HANDSHAKE_FIRST_RETRY_SPREAD_MS + 1);

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it("H5: lỗi đường truyền (active=true) ⇒ phần B KHÔNG nhận lo: không hẹn, không nối", () => {
    const warn = vi.spyOn(console, "warn");
    const s = socketCu();
    // socket.io còn đang tự nối lại ⇒ `active` vẫn true.
    s.fire("connect_error", new Error("xhr poll error"));
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    const daHen = warn.mock.calls.some((c) => String(c[0]).includes("recovery armed"));
    expect(daHen).toBe(false);
    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });

  it("H5b (đối chứng cũ): 5 lần 'xhr poll error', active=true ⇒ vẫn đi bộ đếm cũ và tự disconnect()", () => {
    const s = socketCu();
    for (let i = 0; i < 5; i++) s.fire("connect_error", new Error("xhr poll error"));

    expect(s.disconnect).toHaveBeenCalled();
    expect(m.socketService.getSocket()).toBeNull();
  });

  it("H7: dashboard gọi connect() BA lần trong lúc chờ lần thử đầu ⇒ 0 lần nối trước khi hẹn giờ tới hạn, tổng đúng MỘT", () => {
    tuChoi();

    m.socket.connect();
    m.socket.connect();
    m.socket.connect();
    // P-6: `connect()` không huỷ hẹn giờ để thử ngay.
    expect(soLanNoiLai()).toBe(0);
    vi.advanceTimersByTime(m.HANDSHAKE_FIRST_RETRY_MIN_MS - 1);
    expect(soLanNoiLai()).toBe(0);
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it("H11: tab đã bật cờ chặn request (isApiLoggedOut) lúc bị từ chối ⇒ 0 lượt hồi", () => {
    sf.setApiLoggedOut(true);
    tuChoi();
    sf.setApiLoggedOut(false);

    vi.advanceTimersByTime(NAM_PHUT);
    danhThuc();
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });

  it("H8e: phiên ĐỔI sau khi mở socket, TRƯỚC lần từ chối đầu ⇒ 0 lượt hồi (dấu chụp lúc MỞ)", () => {
    sf.writeNewLoginEpoch(2); // tab khác đăng nhập

    tuChoi();
    vi.advanceTimersByTime(NAM_PHUT);
    danhThuc();
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(0);
    // Q-1 lần 4 (1b): `connect()` gặp socket có sẵn mang dấu phiên CŨ ⇒ dọn nó và dựng ĐÚNG MỘT socket cho phiên MỚI
    // (trước lượt 4: 1 — `connect()` để yên socket phiên cũ). Socket cũ vẫn 0 lần nối lại (kỳ vọng trên, không đổi).
    expect(soLanIo()).toBe(2);
  });
});

describe("H — sau một lần thử hỏng: chỉ thông báo hoàn tất mới cấp lượt", () => {
  it("H2: bị từ chối lại, KHÔNG có thông báo mới ⇒ hẹn giờ / connect() / focus / visibilitychange / 5 phút ⇒ 0 lần thêm", () => {
    tuChoiRoiThuLanDau();
    tuChoi();

    vi.advanceTimersByTime(m.HANDSHAKE_COMPLETION_SPREAD_MS);
    danhThuc();
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it("H3: thông báo hoàn tất TRONG tab tới sau lần từ chối ⇒ đúng MỘT lần thêm", () => {
    tuChoiRoiThuLanDau();
    tuChoi();

    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    expect(soLanNoiLai()).toBe(2);
    expect(soLanIo()).toBe(1);
  });

  it("H3b: thông báo tới GIỮA lúc thử và lúc bị từ chối ⇒ đúng MỘT lần thêm (rải 0–5 s)", () => {
    tuChoiRoiThuLanDau();
    rc.publishRefreshCompleted(); // lần thử đầu còn đang bay
    tuChoi();

    vi.advanceTimersByTime(m.HANDSHAKE_COMPLETION_SPREAD_MS);
    expect(soLanNoiLai()).toBe(2);
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();
    expect(soLanNoiLai()).toBe(2);
    expect(soLanIo()).toBe(1);
  });

  it("H3c: thông báo từ TAB KHÁC (storage), CÙNG kỷ nguyên ⇒ đúng MỘT lần thêm", () => {
    tuChoiRoiThuLanDau();
    tuChoi();

    hoanTatTuTabKhac("id-tab-khac-1", kyNguyenHienTai());
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    expect(soLanNoiLai()).toBe(2);
    expect(soLanIo()).toBe(1);
  });

  it("H3d: CÙNG một thông báo tới hai lần (trong tab rồi qua storage) ⇒ đúng MỘT lần thêm", () => {
    tuChoiRoiThuLanDau();
    tuChoi();

    rc.publishRefreshCompleted();
    const id = rc.latestCompletedId();
    expect(id).not.toBeNull();
    vi.advanceTimersByTime(m.HANDSHAKE_COMPLETION_SPREAD_MS);
    expect(soLanNoiLai()).toBe(2);
    tuChoi(); // lần thử nhờ thông báo ấy cũng bị từ chối
    hoanTatTuTabKhac(id!, kyNguyenHienTai());
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    expect(soLanNoiLai()).toBe(2);
    expect(soLanIo()).toBe(1);
  });

  it("H3d2: thông báo đã dùng tới LẠI sau khi một thông báo khác chen giữa ⇒ không cấp thêm (chỉ tập id đã dùng chặn được)", () => {
    tuChoiRoiThuLanDau();
    rc.publishRefreshCompleted(); // id1 — tới khi lần thử đầu còn bay
    const id1 = rc.latestCompletedId();
    expect(id1).not.toBeNull();
    tuChoi(); // ⇒ id1 được cấp một lượt (hẹn 0–5 s)
    // Trước khi lượt ấy chạy, một thông báo của phiên KHÁC chen vào: không cấp
    // gì, nhưng thành "thông báo mới nhất" lúc thử.
    hoanTatTuTabKhac("id-phien-khac", "ky-nguyen-khac");
    vi.advanceTimersByTime(m.HANDSHAKE_COMPLETION_SPREAD_MS);
    expect(soLanNoiLai()).toBe(2);
    tuChoi();

    // id1 tới lại qua storage.
    hoanTatTuTabKhac(id1!, kyNguyenHienTai());
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    expect(soLanNoiLai()).toBe(2);
    expect(soLanIo()).toBe(1);
  });

  it("H3f: tab khác ĐĂNG NHẬP (kỷ nguyên đổi, Phần A ghi mốc throttle) ⇒ 0 lần thêm, lượt hồi bị huỷ", () => {
    tuChoiRoiThuLanDau();
    tuChoi();

    sf.writeNewLoginEpoch(2);
    sf.writeThrottleAt(Date.now());
    window.dispatchEvent(
      new StorageEvent("storage", { key: "qlts_last_refresh_at", newValue: String(Date.now()) }),
    );
    danhThuc();
    vi.advanceTimersByTime(NAM_PHUT);
    // Một lần làm mới THÀNH CÔNG về sau (phiên mới) cũng không hồi socket của phiên cũ.
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    expect(soLanNoiLai()).toBe(1);
    // Q-1 lần 4 (1b): `connect()` đầu tiên sau khi phiên đổi dọn socket phiên CŨ và dựng ĐÚNG MỘT socket cho phiên MỚI
    // (trước lượt 4: 1). Socket cũ không có thêm lần nối nào (kỳ vọng trên, không đổi).
    expect(soLanIo()).toBe(2);
  });

  it("H3g: thông báo từ tab khác mang kỷ nguyên KHÁC ⇒ 0 lần thêm", () => {
    tuChoiRoiThuLanDau();
    tuChoi();

    hoanTatTuTabKhac("id-ky-nguyen-khac", "ky-nguyen-khac");
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it("H12: mỗi lần thử hỏng đều hạ cờ 'đang bay' ⇒ hai thông báo hợp lệ nối tiếp ⇒ thêm đúng HAI lần", () => {
    tuChoiRoiThuLanDau();
    tuChoi();

    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(m.HANDSHAKE_COMPLETION_SPREAD_MS);
    expect(soLanNoiLai()).toBe(2);
    tuChoi();
    vi.advanceTimersByTime(NAM_PHUT);

    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(m.HANDSHAKE_COMPLETION_SPREAD_MS);

    expect(soLanNoiLai()).toBe(3);
    expect(soLanIo()).toBe(1);
  });

  it("H13: thông báo hoàn tất từ TAB KHÁC tới khi đang NẰM CHỜ ⇒ 0 lần nối ngay, đúng MỘT lần sau khi tua tối đa 5 s (P-6)", () => {
    tuChoiRoiThuLanDau();
    tuChoi(); // nằm chờ: chưa có thông báo nào

    // Thông báo của tab khác tới MỌI tab cùng lúc ⇒ không tab nào được thử ngay.
    hoanTatTuTabKhac("id-tab-khac-p6", kyNguyenHienTai());
    expect(soLanNoiLai()).toBe(1);

    vi.advanceTimersByTime(m.HANDSHAKE_COMPLETION_SPREAD_MS);
    expect(soLanNoiLai()).toBe(2);
    expect(soLanIo()).toBe(1);
  });
});

describe("H — chờ lần làm mới đang bay (B5 bước 6)", () => {
  it("H10a: có làm mới đang bay lúc tới lượt thử ⇒ KHÔNG thử trước khi nó xong; xong (phiên không đổi) ⇒ thử đúng MỘT lần", async () => {
    const bay = treo();
    dieuKhien.refreshDangBay = bay.promise;
    tuChoi();
    vi.advanceTimersByTime(m.HANDSHAKE_FIRST_RETRY_MIN_MS + m.HANDSHAKE_FIRST_RETRY_SPREAD_MS);
    danhThuc();
    await xaMicrotask();
    expect(soLanNoiLai()).toBe(0);

    dieuKhien.refreshDangBay = null;
    bay.tra();
    await xaMicrotask();

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it("H10b: phiên ĐỔI trong lúc chờ lần làm mới ⇒ sau khi chờ xong: 0 lần nối", async () => {
    const bay = treo();
    dieuKhien.refreshDangBay = bay.promise;
    tuChoi();
    vi.advanceTimersByTime(m.HANDSHAKE_FIRST_RETRY_MIN_MS + m.HANDSHAKE_FIRST_RETRY_SPREAD_MS);
    await xaMicrotask();

    sf.writeNewLoginEpoch(2); // tab khác đăng nhập trong lúc chờ
    dieuKhien.refreshDangBay = null;
    bay.tra();
    await xaMicrotask();

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });
});

// H3e (làm mới HỎNG không cấp lượt, đường làm mới THẬT) đã CHUYỂN sang
// `client.handshake-refresh-path.test.ts` (Codex S-5): ở tệp này `refresh.ts`
// bị mock bằng `importActual` trong factory, nên lần làm mới thật và socket có
// thể nghe HAI bản `refresh-completion.ts` khác nhau.

describe("H — socket bị CỐ Ý đóng không bao giờ được phần B nối lại (B2)", () => {
  it("H4: disconnect() khi đang chờ ⇒ 0 trên đối tượng cũ, 0 io(); rồi dashboard connect() ⇒ đúng MỘT io() theo đường cũ", () => {
    tuChoi();
    m.socketService.disconnect();

    vi.advanceTimersByTime(NAM_PHUT);
    rc.publishRefreshCompleted();
    window.dispatchEvent(new Event("focus"));
    vi.advanceTimersByTime(NAM_PHUT);
    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);

    m.socket.connect();

    expect(soLanIo()).toBe(2);
    expect(soLanNoiLai()).toBe(0);
  });

  // Codex rà phần chênh lần 5 (Q-1): bản trước của ca này ĐÒI `io()` thứ hai sau đăng xuất (cờ chặn bật) — chính là
  // lỗ hở "dựng socket khi cờ chặn còn bật". Nay cổng cờ ở đường chung của connect() ⇒ không dựng.
  it("H8d: đăng xuất (dọn state + SocketHandler ngắt) rồi một lời gọi connect() ⇒ cờ chặn còn bật ⇒ KHÔNG dựng socket mới", () => {
    tuChoi();
    // Đường đăng xuất thật: dọn state client, rồi effect của SocketHandler ngắt socket.
    sf.setApiLoggedOut(true);
    sf.bumpAuthGeneration();
    m.socketService.disconnect();

    vi.advanceTimersByTime(NAM_PHUT);
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);
    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);

    m.socket.connect();

    expect(soLanIo()).toBe(1);
    expect(soLanNoiLai()).toBe(0);
  });

  it("H8d2: cờ chặn request BẬT khi đang chờ, socket CHƯA bị ngắt ⇒ tín hiệu + dashboard connect() ⇒ 0/0", () => {
    tuChoi();
    sf.setApiLoggedOut(true);

    vi.advanceTimersByTime(NAM_PHUT);
    danhThuc();
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });

  it("H8a: đang chờ ⇒ máy chủ báo buộc đổi mật khẩu rồi cắt ⇒ mọi tín hiệu ⇒ 0/0", () => {
    tuChoi();
    socketCu().fire("password_change_required");
    socketCu().fire("disconnect", "io server disconnect");

    vi.advanceTimersByTime(NAM_PHUT);
    danhThuc();
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });

  it("H8a2: đang chờ ⇒ máy chủ cắt KHÔNG báo trước ⇒ 0/0, và vẫn sang /session-refresh như cũ", () => {
    tuChoi();
    socketCu().fire("disconnect", "io server disconnect");

    vi.advanceTimersByTime(NAM_PHUT);
    danhThuc();
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
    expect(assign).toHaveBeenCalledWith("/session-refresh?redirect=%2Fleads");
  });

  it("H8a3: đang chờ ⇒ cắt tạm ĐÃ xác nhận (realtime_suspended) ⇒ đúng MỘT lần nối do scheduleRealtimeRetry, phần B thêm 0", () => {
    tuChoi();
    socketCu().fire("realtime_suspended", { reason: "redis_unavailable" });
    socketCu().fire("disconnect", "io server disconnect");

    vi.advanceTimersByTime(1000); // lần thử lại của đường tạm
    expect(soLanNoiLai()).toBe(1);
    // Lần nối lại ấy cũng bị máy chủ từ chối ⇒ phần B vẫn không nhận lo.
    tuChoi();
    danhThuc();
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it("H8b: máy chủ cắt TRƯỚC, connect_error tới MUỘN ⇒ 0 lượt hồi, kể cả khi dashboard gọi connect()", () => {
    noiDuoc();
    socketCu().fire("disconnect", "io server disconnect");
    tuChoi();

    vi.advanceTimersByTime(NAM_PHUT);
    danhThuc();
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);
    danhThucRoiCho();

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });

  it("H8f: đang chờ thì phiên ĐỔI ⇒ hẹn giờ + mọi tín hiệu ⇒ 0 lần nối lại socket cũ", () => {
    tuChoi();
    sf.writeNewLoginEpoch(2);

    vi.advanceTimersByTime(NAM_PHUT);
    danhThuc();
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(0);
    // Q-1 lần 4 (1b): `connect()` gặp socket phiên CŨ ⇒ dọn nó, dựng ĐÚNG MỘT socket cho phiên MỚI (trước lượt 4: 1).
    expect(soLanIo()).toBe(2);
  });

  it("H8g: server_shutdown ⇒ phiên ĐỔI ⇒ hẹn giờ attemptReconnect chạy ⇒ 0 nối lại, 0 io() mới", () => {
    noiDuoc();
    socketCu().fire("server_shutdown", { message: "restart" });
    sf.writeNewLoginEpoch(2);

    vi.advanceTimersByTime(2 * 60_000);

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });

  it("H8g (đối chứng): server_shutdown, phiên KHÔNG đổi ⇒ vẫn dựng socket mới như cũ (NỢ-SK-1)", () => {
    noiDuoc();
    socketCu().fire("server_shutdown", { message: "restart" });

    vi.advanceTimersByTime(1000);

    expect(soLanIo()).toBe(2);
  });
});

describe("H8c — revalidate_auth từ chối: mỗi action một ca", () => {
  /** Tới lượt revalidate đầu tiên và trả lời bằng lời từ chối mang `reason`. */
  function revalidateTuChoi(reason: string) {
    noiDuoc();
    vi.advanceTimersByTime(REVALIDATE_INTERVAL_MS);
    const luot = socketCu().emit.mock.calls.filter(([event]) => event === "revalidate_auth");
    expect(luot, "không có lượt revalidate_auth nào").toHaveLength(1);
    const callback = luot[0][1] as (r: { valid: boolean; reason?: string }) => void;
    callback({ valid: false, reason });
  }

  it("H8c-retry: lý do tạm ⇒ đúng MỘT lần nối do đường cũ; bị từ chối sau đó ⇒ phần B thêm 0", () => {
    revalidateTuChoi("Realtime temporarily unavailable");

    vi.advanceTimersByTime(1000);
    expect(soLanNoiLai()).toBe(1);
    tuChoi();
    vi.advanceTimersByTime(NAM_PHUT);
    danhThuc();
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it.each([
    ["password-change", "Password change required"],
    ["force-login", "Session revoked"],
    ["reauth", "Validation error"],
  ])("H8c-%s: ⇒ 0 lần nối, 0 io() mới", (_action, reason) => {
    revalidateTuChoi(reason);

    tuChoi();
    vi.advanceTimersByTime(NAM_PHUT);
    window.dispatchEvent(new Event("focus"));
    document.dispatchEvent(new Event("visibilitychange"));
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });
});

describe("H — không lối nào của connect_error dẫn tới đăng xuất / chuyển trang", () => {
  it("H6: chuỗi từ chối + lượt hồi + thông báo + thêm 5 lần từ chối ⇒ không chặn request, không điều hướng, không dọn store", () => {
    tuChoiRoiThuLanDau();
    tuChoi();
    rc.publishRefreshCompleted();
    vi.advanceTimersByTime(m.HANDSHAKE_COMPLETION_SPREAD_MS);
    tuChoi();
    for (let i = 0; i < 5; i++) tuChoi();
    vi.advanceTimersByTime(NAM_PHUT);

    expect(sf.isApiLoggedOut()).toBe(false);
    expect(assign).not.toHaveBeenCalled();
    expect(dieuHuong).toEqual([]);
    expect(authStore.logout).not.toHaveBeenCalled();
    expect(toastError).not.toHaveBeenCalled();
  });
});

describe("H — hồi thành công giữ nguyên listener (nối lại CHÍNH đối tượng cũ)", () => {
  it("H9: listener gắn qua socket.on TRƯỚC lần từ chối ⇒ sau khi hồi nhận đúng MỘT sự kiện", () => {
    const nhan: unknown[] = [];
    const listener: Handler = (payload) => nhan.push(payload);
    m.socket.on("data_updated", listener);
    tuChoi();
    vi.advanceTimersByTime(m.HANDSHAKE_FIRST_RETRY_MIN_MS + m.HANDSHAKE_FIRST_RETRY_SPREAD_MS);

    // Máy chủ nhận lần bắt tay ấy rồi phát một sự kiện tới socket đang dùng.
    const dangDung = m.socketService.getSocket() as unknown as SocketGia;
    expect(dangDung).not.toBeNull();
    noiDuoc(dangDung);
    dangDung.fire("data_updated", { resource: "lead" });

    expect(nhan).toEqual([{ resource: "lead" }]);
  });

  it("B7: ba dòng console — hẹn hồi, lần thử (kèm nguồn), đã hồi; không chứa danh tính", () => {
    const warn = vi.spyOn(console, "warn");
    const info = vi.spyOn(console, "info");

    tuChoi();
    vi.advanceTimersByTime(m.HANDSHAKE_FIRST_RETRY_MIN_MS + m.HANDSHAKE_FIRST_RETRY_SPREAD_MS);
    noiDuoc();

    const dong = [...warn.mock.calls, ...info.mock.calls].map((c) => c.map(String).join(" "));
    expect(dong).toContain("[SocketService] handshake refused — recovery armed");
    expect(dong).toContain("[SocketService] recovery attempt (source=timer)");
    expect(dong).toContain("[SocketService] recovered");
    const kyNguyen = kyNguyenHienTai();
    expect(dong.some((d) => d.includes(kyNguyen))).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// Ca K — Codex rà mã 11-12-2026: S-2 (R10 thuộc ĐÚNG socket, ĐÚNG phiên) và S-1
// ---------------------------------------------------------------------------

/** Lý do tạm của worker suy giảm — đường R10 (`scheduleRealtimeRetry`), không phải phần B. */
const LY_DO_TAM = "Realtime temporarily unavailable";

/** Máy chủ từ chối bắt tay bằng lý do TẠM. */
function tuChoiTam(s = socketCu()) {
  s.active = false;
  s.connected = false;
  s.fire("connect_error", new Error(LY_DO_TAM));
}

/**
 * Thay socket: `disconnect()` (đăng xuất / unmount) rồi dashboard `connect()` ⇒
 * `io()` dựng đối tượng MỚI; đối tượng cũ vẫn còn handler của nó (callback muộn).
 */
function thaySocket(): SocketGia {
  m.socketService.disconnect();
  m.socket.connect();
  expect(soLanIo(), "phải dựng đúng MỘT socket mới").toBe(2);
  return kho.sockets[1];
}

/** Cắt tạm ĐÃ XÁC NHẬN (R10): máy chủ báo `realtime_suspended` rồi cắt. */
function catTamDaXacNhan(s = socketCu()) {
  s.fire("realtime_suspended", { reason: "redis_unavailable" });
  s.active = false;
  s.connected = false;
  s.fire("disconnect", "io server disconnect");
}

function daHenHoi(warn: { mock: { calls: unknown[][] } }): boolean {
  return warn.mock.calls.some((c) => String(c[0]).includes("recovery armed"));
}

describe("K — lỗi / lần cắt của socket CŨ không chạm socket mới (S-2)", () => {
  it("K1: lỗi TẠM của socket CŨ tới sau khi đã thay socket ⇒ không hẹn R10 cho socket mới; 0 connect() trên cả hai", () => {
    const moi = thaySocket();

    tuChoiTam(socketCu()); // callback muộn của đối tượng cũ
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai(moi)).toBe(0);
    expect(soLanNoiLai(socketCu())).toBe(0);
    expect(soLanIo()).toBe(2);
  });

  // P-7 (Codex rà phần chênh): handler `realtime_suspended` và `disconnect` của
  // socket CŨ nay bỏ qua từ đầu ⇒ ca này KHÔNG còn đi tới `scheduleRealtimeRetry`.
  // Bất biến giữ nguyên; tên ca đổi cho khớp (bản cũ: "R10 hẹn cho ĐÚNG đối tượng
  // cũ"). Hai lớp R10 cũ (đích tường minh, `mayRealtimeRetry` kiểm đúng socket)
  // vẫn được đo khi bỏ cả hai guard P-7 — nhánh bản phá `sk3-x4`, `sk3-x5`
  // (lượt Q-1..Q-5: dựng lại thành `sk4r-x4`, `sk4r-x5`).
  it("K1b: lần cắt tạm ĐÃ XÁC NHẬN của socket CŨ tới muộn ⇒ không connect() socket mới, cũng không nối lại đối tượng cũ", () => {
    const moi = thaySocket();

    catTamDaXacNhan(socketCu());
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai(moi)).toBe(0);
    expect(soLanNoiLai(socketCu())).toBe(0);
    expect(soLanIo()).toBe(2);
  });

  it("K2: lỗi THƯỜNG của socket CŨ (bị từ chối / đường truyền) sau khi thay socket ⇒ bộ đếm 5 lần của socket mới không tăng, không bật tự lành", () => {
    const warn = vi.spyOn(console, "warn");
    const moi = thaySocket();
    const cu = socketCu();

    cu.active = false;
    cu.fire("connect_error", new Error(LY_DO_TU_CHOI));
    cu.active = true;
    cu.fire("connect_error", new Error("xhr poll error"));
    // Socket mới gặp BA lỗi đường truyền của chính nó: dưới ngưỡng 5 — chỉ chạm
    // ngưỡng nếu hai lỗi của socket cũ bị đếm vào.
    for (let i = 0; i < 3; i++) moi.fire("connect_error", new Error("xhr poll error"));

    expect(m.socketService.getSocket() as unknown).toBe(moi);
    expect(moi.disconnect).not.toHaveBeenCalled();
    expect(daHenHoi(warn)).toBe(false);
  });
});

describe("K — hẹn giờ R10 kiểm lại NGAY trước khi nối (S-2)", () => {
  it("K3: lỗi tạm đã hẹn R10; trong lúc chờ phiên ĐỔI (thế hệ phiên của tab tăng — đăng nhập lại) ⇒ hẹn giờ chạy KHÔNG connect()", () => {
    tuChoiTam();
    sf.markAuthenticatedSession(); // thế hệ tăng; cờ chặn request vẫn tắt

    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });

  it("K4: lỗi tạm đã hẹn R10; trong lúc chờ tab ĐĂNG XUẤT (cờ chặn request bật, dấu phiên chưa đổi) ⇒ không connect()", () => {
    tuChoiTam();
    sf.setApiLoggedOut(true);

    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });

  it("K4b: lỗi tạm đã hẹn R10; trong lúc chờ tab sang trang BUỘC ĐỔI MẬT KHẨU ⇒ không connect()", () => {
    tuChoiTam();
    locationGia.pathname = FORCED_PASSWORD_CHANGE_PATH;

    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });

  it("K5 (ca Codex): lần thử của phần B (hẹn giờ, đang bay) bị từ chối TẠM ⇒ R10 hẹn; phiên đổi trước khi R10 chạy ⇒ không connect()", () => {
    tuChoiRoiThuLanDau(); // phần B đã nối lại một lần, lần thử ấy đang bay
    tuChoiTam(); // worker suy giảm từ chối lần thử ấy ⇒ R10 hẹn
    sf.writeNewLoginEpoch(2); // tab khác đăng nhập trước khi R10 chạy

    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it("K6: socket bị CỐ Ý đóng (máy chủ báo buộc đổi mật khẩu) nhận lỗi TẠM ⇒ không bao giờ connect()", () => {
    socketCu().fire("password_change_required");
    // `assign` là hàm giả ⇒ trang KHÔNG đổi: chỉ dấu "cố ý đóng" chặn được.
    tuChoiTam();

    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });

  it("K6b: socket từng được R10 nối lại sau cắt tạm ĐÃ XÁC NHẬN, rồi bị CỐ Ý đóng (buộc đổi mật khẩu), rồi nhận lỗi TẠM ⇒ quyền R10 cũ đã mất: 0 lần thêm", () => {
    noiDuoc();
    catTamDaXacNhan();
    vi.advanceTimersByTime(1000);
    expect(soLanNoiLai(), "R10 phải nối lại sau cắt tạm").toBe(1);
    noiDuoc(); // lần nối ấy thành công

    socketCu().fire("password_change_required");
    tuChoiTam();
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it("K6c: lỗi tạm đã hẹn R10; TRONG lúc chờ socket bị CỐ Ý đóng (buộc đổi mật khẩu) ⇒ hẹn giờ không connect() — dấu 'cố ý đóng' kiểm NGAY TRƯỚC khi nối, không chỉ lúc hẹn", () => {
    tuChoiTam();
    socketCu().fire("password_change_required");
    // `assign` là hàm giả ⇒ trang KHÔNG đổi: chỉ dấu "cố ý đóng" chặn được.

    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });
});

describe("K — đối chứng: R10 VẪN thử khi phiên không đổi (S-2)", () => {
  it("K7 (đối chứng): cắt tạm ĐÃ XÁC NHẬN, phiên không đổi ⇒ R10 VẪN connect() đúng socket ấy sau 1 s", () => {
    noiDuoc();
    catTamDaXacNhan();

    vi.advanceTimersByTime(999);
    expect(soLanNoiLai()).toBe(0);
    vi.advanceTimersByTime(1);

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it("K7b (đối chứng): lần thử R10 sau cắt tạm ĐÃ XÁC NHẬN lại bị từ chối TẠM ⇒ vòng R10 vẫn thử tiếp (lùi 2 s)", () => {
    noiDuoc();
    catTamDaXacNhan();
    vi.advanceTimersByTime(1000);
    expect(soLanNoiLai()).toBe(1);

    tuChoiTam(); // Redis vẫn mất: worker từ chối lần thử ấy
    vi.advanceTimersByTime(1999);
    expect(soLanNoiLai()).toBe(1);
    vi.advanceTimersByTime(1);

    expect(soLanNoiLai()).toBe(2);
    expect(soLanIo()).toBe(1);
  });

  it("K8 (đối chứng): revalidate_auth từ chối với lý do tạm (retry), phiên không đổi ⇒ R10 VẪN nối lại đúng socket ấy", () => {
    noiDuoc();
    vi.advanceTimersByTime(REVALIDATE_INTERVAL_MS);
    const luot = socketCu().emit.mock.calls.filter(([event]) => event === "revalidate_auth");
    expect(luot, "không có lượt revalidate_auth nào").toHaveLength(1);
    const callback = luot[0][1] as (r: { valid: boolean; reason?: string }) => void;
    callback({ valid: false, reason: LY_DO_TAM });
    expect(soLanNoiLai()).toBe(0);

    vi.advanceTimersByTime(1000);

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it("K9 (đối chứng): lỗi TẠM thường, phiên không đổi ⇒ R10 VẪN nối lại sau 1 s", () => {
    tuChoiTam();

    vi.advanceTimersByTime(999);
    expect(soLanNoiLai()).toBe(0);
    vi.advanceTimersByTime(1);

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });
});

describe("K — dấu phiên gốc chụp NGAY TRƯỚC io() (S-1)", () => {
  it("K10: phiên ĐỔI ngay TRONG lời gọi io() (thế hệ phiên tăng đồng bộ), rồi bắt tay bị từ chối ⇒ KHÔNG bật tự lành", () => {
    const warn = vi.spyOn(console, "warn");
    m.socketService.disconnect();
    kho.viec.trongIo = () => {
      sf.bumpAuthGeneration();
    };
    m.socket.connect();
    expect(soLanIo()).toBe(2);
    const moi = kho.sockets[1];

    tuChoi(moi);
    vi.advanceTimersByTime(NAM_PHUT);

    expect(daHenHoi(warn)).toBe(false);
    expect(soLanNoiLai(moi)).toBe(0);
    expect(soLanIo()).toBe(2);
  });
});

// ---------------------------------------------------------------------------
// Ca P — Codex rà PHẦN CHÊNH 11-12-2026:
//  - P-1: ACK `revalidate_auth` và `server_shutdown` giữ ĐÚNG socket và dấu phiên
//    GỐC (chụp lúc gửi / lúc mở socket), kiểm TRƯỚC mọi tác động;
//  - P-2: ACK `retry` hết hiệu lực khi có lệnh đóng có chủ ý sau lúc gửi;
//  - P-7: handler của socket CŨ không chạm trạng thái của socket hiện tại hay
//    trạng thái dùng chung của tab (kể cả các handler rà thêm: `connect`,
//    `password_change_required`).
// ---------------------------------------------------------------------------

type TraLoiRevalidate = (r: { valid: boolean; reason?: string }) => void;

/**
 * Socket `s` nối được rồi tới lượt `revalidate_auth` đầu ⇒ trả về callback ACK
 * mà dịch vụ gửi kèm (CHƯA gọi) — để ca kiểm cho nó "về muộn".
 */
function guiRevalidate(s = socketCu()): TraLoiRevalidate {
  noiDuoc(s);
  vi.advanceTimersByTime(REVALIDATE_INTERVAL_MS);
  const luot = s.emit.mock.calls.filter(([event]) => event === "revalidate_auth");
  expect(luot, "không có lượt revalidate_auth nào").toHaveLength(1);
  return luot[0][1] as TraLoiRevalidate;
}

/** URL `/session-refresh` khi máy chủ cắt KHÔNG báo trước ở trang `/leads` (§6.3). */
const SESSION_REFRESH_LEADS = "/session-refresh?redirect=%2Fleads";

describe("P-1 — ACK revalidate_auth thuộc ĐÚNG socket và ĐÚNG phiên lúc GỬI", () => {
  it("P1a (đối chứng P-6 thứ nhất): ACK `retry` của socket CŨ về SAU khi đã thay socket, socket MỚI đang chờ R10 ⇒ socket mới nguyên trạng: không bị ngắt, hẹn R10 của nó vẫn nối ĐÚNG hạn, không connect() thêm", () => {
    const ack = guiRevalidate();
    const moi = thaySocket();
    tuChoiTam(moi); // socket mới: R10 hẹn 1 s

    ack({ valid: false, reason: LY_DO_TAM }); // ACK muộn của socket cũ

    expect(moi.disconnect).not.toHaveBeenCalled();
    vi.advanceTimersByTime(999);
    expect(soLanNoiLai(moi)).toBe(0);
    vi.advanceTimersByTime(1);
    expect(soLanNoiLai(moi)).toBe(1);
    vi.advanceTimersByTime(NAM_PHUT);
    expect(soLanNoiLai(moi)).toBe(1);
    expect(soLanNoiLai(socketCu())).toBe(0);
    expect(soLanIo()).toBe(2);
  });

  it("P1a2: ACK 'Session revoked' của socket CŨ về sau khi đã thay socket (CÙNG phiên) ⇒ không ngắt socket mới, không đăng xuất, không chuyển trang", () => {
    const ack = guiRevalidate();
    const moi = thaySocket();
    noiDuoc(moi);

    ack({ valid: false, reason: "Session revoked" });

    expect(moi.disconnect).not.toHaveBeenCalled();
    expect(m.socketService.getSocket() as unknown).toBe(moi);
    expect(sf.isApiLoggedOut()).toBe(false);
    expect(authStore.logout).not.toHaveBeenCalled();
    expect(dieuHuong).toEqual([]);
  });

  it("P1b: ACK 'Session revoked' của CHÍNH socket hiện tại nhưng phiên ĐÃ ĐỔI kể từ lúc mở socket (tab khác đăng nhập) ⇒ không tác động nào: không ngắt, không đăng xuất, không chuyển trang", () => {
    const ack = guiRevalidate();
    sf.writeNewLoginEpoch(2); // tab khác đăng nhập: kỷ nguyên đổi, cờ chặn request vẫn tắt

    ack({ valid: false, reason: "Session revoked" });

    expect(socketCu().disconnect).not.toHaveBeenCalled();
    expect(m.socketService.getSocket() as unknown).toBe(socketCu());
    expect(sf.isApiLoggedOut()).toBe(false);
    expect(authStore.logout).not.toHaveBeenCalled();
    expect(dieuHuong).toEqual([]);
  });
});

describe("P-1 — server_shutdown dùng ĐÚNG socket và dấu phiên GỐC", () => {
  // Q-2 (Codex rà phần chênh lần 2): thêm kỳ vọng cuối — phép kiểm phiên chạy
  // NGAY khi nhận, nên thông báo của phiên cũ không được cả `disconnect()` (dừng
  // heartbeat / revalidation, huỷ hẹn, bỏ `this.socket`). Hai kỳ vọng đầu đứng
  // TRƯỚC, mang nhãn riêng: bản phá chỉ dời phép kiểm xuống sau `disconnect()`
  // đỏ ở kỳ vọng cuối; bản phá bỏ cả lớp dấu GỐC ở hẹn giờ đỏ ở kỳ vọng đầu.
  it("P1c: phiên ĐỔI GIỮA lúc mở socket và lúc nhận server_shutdown (tab khác đăng nhập) ⇒ không dựng socket mới, cũng không ngắt — dấu được kiểm là dấu GỐC, NGAY khi nhận", () => {
    noiDuoc();
    sf.writeNewLoginEpoch(2); // TRƯỚC thông báo (H8g phủ đổi phiên SAU thông báo)
    socketCu().fire("server_shutdown", { message: "restart" });

    vi.advanceTimersByTime(2 * 60_000);

    expect(soLanIo(), "không được dựng socket mới cho phiên cũ").toBe(1);
    expect(soLanNoiLai()).toBe(0);
    expect(
      socketCu().disconnect,
      "Q-2: thông báo của phiên cũ không được gọi disconnect() (kiểm phải đứng TRƯỚC)",
    ).not.toHaveBeenCalled();
  });

  it("P1d: server_shutdown của socket CŨ (đã bị thay) ⇒ không ngắt socket hiện tại, không hẹn dựng lại", () => {
    noiDuoc();
    const moi = thaySocket();
    noiDuoc(moi);

    socketCu().fire("server_shutdown", { message: "restart" });
    vi.advanceTimersByTime(2 * 60_000);

    expect(moi.disconnect).not.toHaveBeenCalled();
    expect(m.socketService.getSocket() as unknown).toBe(moi);
    expect(soLanIo()).toBe(2);
  });
});

describe("P-2 — ACK `retry` hết hiệu lực khi có lệnh đóng có chủ ý sau lúc gửi", () => {
  it("P2a: gửi revalidate_auth ⇒ máy chủ báo buộc đổi mật khẩu ⇒ ACK `retry` về khi trang CHƯA kịp chuyển ⇒ 0 lần connect() thêm, quyền R10 không được cấp", () => {
    const ack = guiRevalidate();
    socketCu().fire("password_change_required");
    // `assign` là hàm giả ⇒ trang KHÔNG đổi: chỉ "lần đóng có chủ ý sau lúc gửi" chặn được.

    ack({ valid: false, reason: LY_DO_TAM });
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(0);
    expect(soLanIo()).toBe(1);
  });
});

describe("P-7 — handler của socket CŨ không chạm trạng thái dùng chung", () => {
  it("P7a (đối chứng P-6 thứ hai): lần cắt 'io server disconnect' của socket CŨ tới muộn khi socket MỚI đang chờ R10 ⇒ socket mới vẫn nối ĐÚNG hạn", () => {
    const moi = thaySocket();
    tuChoiTam(moi); // socket mới: R10 hẹn 1 s

    socketCu().fire("disconnect", "io server disconnect");

    vi.advanceTimersByTime(999);
    expect(soLanNoiLai(moi)).toBe(0);
    vi.advanceTimersByTime(1);
    expect(soLanNoiLai(moi)).toBe(1);
    expect(soLanIo()).toBe(2);
  });

  it("P7a2: lần ngắt (lý do thường) của socket CŨ tới muộn ⇒ revalidation của socket MỚI KHÔNG bị dừng", () => {
    const moi = thaySocket();
    noiDuoc(moi);

    socketCu().fire("disconnect", "transport close");
    vi.advanceTimersByTime(REVALIDATE_INTERVAL_MS);

    const luot = moi.emit.mock.calls.filter(([event]) => event === "revalidate_auth");
    expect(luot).toHaveLength(1);
  });

  it("P7a3: lần cắt KHÔNG báo trước của socket CŨ tới muộn ⇒ KHÔNG chặn request, KHÔNG sang /session-refresh", () => {
    const moi = thaySocket();
    noiDuoc(moi);

    socketCu().fire("disconnect", "io server disconnect");

    expect(sf.isApiLoggedOut()).toBe(false);
    expect(assign).not.toHaveBeenCalled();
  });

  it("P7b: socket CŨ nhận realtime_suspended (tới muộn) ⇒ lần cắt sau của socket MỚI KHÔNG được coi là cắt tạm: vẫn chặn request + sang /session-refresh", () => {
    const moi = thaySocket();
    noiDuoc(moi);

    socketCu().fire("realtime_suspended", { reason: "redis_unavailable" });
    moi.active = false;
    moi.connected = false;
    moi.fire("disconnect", "io server disconnect");

    expect(sf.isApiLoggedOut()).toBe(true);
    expect(assign).toHaveBeenCalledWith(SESSION_REFRESH_LEADS);
  });

  it("P7c (rà cả tệp — `connect`): socket CŨ nối được (connect muộn) khi socket MỚI đang chờ R10 ⇒ hẹn R10 của socket mới KHÔNG bị huỷ", () => {
    const moi = thaySocket();
    tuChoiTam(moi); // socket mới: R10 hẹn 1 s

    noiDuoc(socketCu());

    vi.advanceTimersByTime(999);
    expect(soLanNoiLai(moi)).toBe(0);
    vi.advanceTimersByTime(1);
    expect(soLanNoiLai(moi)).toBe(1);
  });

  it("P7d (rà cả tệp — `password_change_required`): socket CŨ nhận thông báo buộc đổi mật khẩu (tới muộn) ⇒ lần cắt KHÔNG báo trước của socket MỚI vẫn chặn request + sang /session-refresh (cờ đổi mật khẩu không bị bật hộ)", () => {
    const moi = thaySocket();
    noiDuoc(moi);

    socketCu().fire("password_change_required");
    moi.active = false;
    moi.connected = false;
    moi.fire("disconnect", "io server disconnect");

    expect(sf.isApiLoggedOut()).toBe(true);
    expect(assign).toHaveBeenCalledWith(SESSION_REFRESH_LEADS);
  });

  it("P7d2 (đối chứng — GIỮ hành vi siết): socket CŨ nhận thông báo buộc đổi mật khẩu (tới muộn) ⇒ VẪN đưa tới form đổi mật khẩu", () => {
    const moi = thaySocket();
    noiDuoc(moi);

    socketCu().fire("password_change_required");

    expect(assign).toHaveBeenCalledWith("/settings?forced=true");
  });
});

// ---------------------------------------------------------------------------
// Ca Q — Codex rà PHẦN CHÊNH lần 2 (11-12-2026, Q-1 / Q-2 / Q-3 / Q-5): sự kiện
// hay phản hồi của PHIÊN CŨ không tác động lên TAB đang thuộc phiên khác. Mọi
// tác động loại hai đi qua MỘT helper (`eventBelongsToCurrentSession`). Ma trận
// cho mỗi điểm gọi:
//  (a) cùng phiên — đối chứng: tác động CÓ xảy ra;
//  (b) CHÍNH socket hiện tại, kỷ nguyên đăng nhập đã đổi: KHÔNG xảy ra;
//  (c) socket đã bị thay + kỷ nguyên đổi: KHÔNG xảy ra.
// Ca đã có từ trước KHÔNG viết lại (bảng đủ ở tệp bàn giao) — ví dụ (a) H5b,
// H8a2, H8g-đối chứng, P7d2; (b) P1b, P1c, H8g; phần "đúng socket" của (c)
// P1a2, P1d, P7a3, P7b, P7c, P7d, K2.
// "Kỷ nguyên đổi" = tab khác đăng nhập (`writeNewLoginEpoch`): cờ chặn request
// vẫn TẮT, nên chỉ dấu phiên GỐC phân biệt được.
// ---------------------------------------------------------------------------

describe("Q — `connect` của phiên cũ không chạy việc dùng chung của tab", () => {
  it("Q-CN-a (đối chứng): CÙNG phiên — socket hiện tại nối được ⇒ callback làm mới dữ liệu của tab (onReconnect) chạy đúng MỘT lần", () => {
    const lamMoiDuLieu = vi.fn();
    m.socketService.onReconnect(lamMoiDuLieu);

    noiDuoc();

    expect(lamMoiDuLieu).toHaveBeenCalledTimes(1);
  });

  it("Q-CN-b: kỷ nguyên ĐỔI (tab khác đăng nhập) rồi CHÍNH socket hiện tại nối được ⇒ KHÔNG chạy callback làm mới dữ liệu của tab", () => {
    const lamMoiDuLieu = vi.fn();
    m.socketService.onReconnect(lamMoiDuLieu);
    sf.writeNewLoginEpoch(2);

    noiDuoc();

    expect(lamMoiDuLieu).not.toHaveBeenCalled();
  });
});

describe("Q-1 — lần cắt của phiên cũ không chặn API, không chuyển trang", () => {
  it("Q1b: kỷ nguyên ĐỔI (tab khác đăng nhập) rồi CHÍNH socket hiện tại bị máy chủ cắt KHÔNG báo trước ⇒ API vẫn mở, không sang /session-refresh", () => {
    noiDuoc();
    sf.writeNewLoginEpoch(2);

    socketCu().active = false;
    socketCu().connected = false;
    socketCu().fire("disconnect", "io server disconnect");

    expect(sf.isApiLoggedOut()).toBe(false);
    expect(assign).not.toHaveBeenCalled();
  });
});

describe("Q — connect_error của phiên cũ không chạm trạng thái dùng chung", () => {
  it("Q-CE-b: kỷ nguyên ĐỔI rồi CHÍNH socket hiện tại gặp 5 lỗi đường truyền ⇒ dịch vụ KHÔNG tự disconnect() (bộ đếm 5 lần không chạy cho sự kiện của phiên cũ)", () => {
    const s = socketCu();
    sf.writeNewLoginEpoch(2);

    for (let i = 0; i < 5; i++) s.fire("connect_error", new Error("xhr poll error"));

    expect(s.disconnect).not.toHaveBeenCalled();
  });
});

describe("Q-5 — lệnh buộc đổi mật khẩu của phiên cũ không điều hướng tab", () => {
  it("Q5b: kỷ nguyên ĐỔI rồi CHÍNH socket hiện tại nhận password_change_required ⇒ KHÔNG tới form đổi mật khẩu", () => {
    noiDuoc();
    sf.writeNewLoginEpoch(2);

    socketCu().fire("password_change_required");

    expect(assign).not.toHaveBeenCalled();
  });

  it("Q5c (đối chứng của P7d2): kỷ nguyên ĐỔI rồi socket bị THAY (phiên mới có socket riêng), socket CŨ nhận password_change_required ⇒ KHÔNG tới form đổi mật khẩu", () => {
    sf.writeNewLoginEpoch(2); // đăng nhập lại ⇒ phiên mới; SocketHandler dựng socket mới
    const moi = thaySocket();
    noiDuoc(moi);

    socketCu().fire("password_change_required");

    expect(assign).not.toHaveBeenCalled();
  });
});

describe("Q-3 — ACK mơ hồ về SAU một lần cố ý đóng không kéo tab khỏi luồng đổi mật khẩu", () => {
  it.each(["Validation error", "Auth state unavailable", "Some future reason"])(
    "Q3: gửi revalidate_auth ⇒ máy chủ báo buộc đổi mật khẩu ⇒ ACK '%s' về sau ⇒ trang vẫn ở luồng đổi mật khẩu: không chặn request, không dọn đăng nhập, không sang /login",
    (reason) => {
      const ack = guiRevalidate();
      socketCu().fire("password_change_required");
      expect(assign, "tiền đề: tab đã được đưa tới form đổi mật khẩu").toHaveBeenCalledWith(
        "/settings?forced=true",
      );

      ack({ valid: false, reason });

      expect(sf.isApiLoggedOut()).toBe(false);
      expect(authStore.logout).not.toHaveBeenCalled();
      expect(dieuHuong).toEqual([]);
    },
  );

  it("Q3-dc (đối chứng — bằng chứng thu hồi RÕ RÀNG vẫn đăng xuất): gửi ⇒ máy chủ báo buộc đổi mật khẩu ⇒ ACK 'Session revoked' của ĐÚNG socket, ĐÚNG phiên ⇒ VẪN chặn request + /login?force_login=true", () => {
    const ack = guiRevalidate();
    socketCu().fire("password_change_required");

    ack({ valid: false, reason: "Session revoked" });

    expect(sf.isApiLoggedOut()).toBe(true);
    expect(dieuHuong).toEqual([
      "/login?force_login=true&reason=session_expired&redirect=%2Fleads",
    ]);
  });
});

// ---------------------------------------------------------------------------
// Ca Q lượt 3 — Codex rà PHẦN CHÊNH lần 3 (12-12-2026).
//  - Q-1: hai nhịp định kỳ (heartbeat, revalidation) giữ ĐÚNG đối tượng + dấu
//    GỐC của lần khởi động và kiểm helper TRƯỚC khi gửi; hai hẹn giờ dùng chung
//    (R10, dựng lại sau `server_shutdown`) chỉ xoá tham chiếu khi nó còn trỏ tới
//    CHÍNH hẹn giờ đang chạy.
//  - Q-3: bộ đếm cố ý đóng KHÔNG chặn `password-change` (đối chứng của Q3-dc).
//  - Q-5: `forbidRecovery` huỷ lượt hồi NGAY khi nhận sự kiện của phiên cũ.
// ---------------------------------------------------------------------------

const HEARTBEAT_INTERVAL_MS = 30_000;

function soLanGui(s: SocketGia, event: string): number {
  return s.emit.mock.calls.filter(([e]) => e === event).length;
}

describe("Q-1 lượt 3 — nhịp định kỳ của phiên cũ không gửi gì", () => {
  it("Q1-hb-a (đối chứng): CÙNG phiên ⇒ sau 30 s gửi đúng MỘT ping", () => {
    noiDuoc();

    vi.advanceTimersByTime(HEARTBEAT_INTERVAL_MS);

    expect(soLanGui(socketCu(), "ping")).toBe(1);
  });

  it("Q1-hb-b: kỷ nguyên ĐỔI (tab khác đăng nhập) trước nhịp heartbeat ⇒ KHÔNG ping cho phiên cũ", () => {
    noiDuoc();
    sf.writeNewLoginEpoch(2);

    vi.advanceTimersByTime(HEARTBEAT_INTERVAL_MS);

    expect(soLanGui(socketCu(), "ping")).toBe(0);
  });

  it("Q1-rv-b: kỷ nguyên ĐỔI trước nhịp revalidation ⇒ KHÔNG gửi revalidate_auth cho phiên cũ", () => {
    noiDuoc();
    sf.writeNewLoginEpoch(2);

    vi.advanceTimersByTime(REVALIDATE_INTERVAL_MS);

    expect(soLanGui(socketCu(), "revalidate_auth")).toBe(0);
  });
});

describe("Q-1 lượt 3 — hẹn giờ dùng chung chỉ xoá tham chiếu của CHÍNH nó", () => {
  /**
   * Hẹn giờ R10 đang chạy nối lại socket; lần nối ấy bị từ chối TẠM ngay trong
   * lời gọi ⇒ `scheduleRealtimeRetry` đặt hẹn KẾ TIẾP trước khi callback cũ kết
   * thúc. Callback cũ xoá tham chiếu vô điều kiện ⇒ hẹn kế tiếp không ai huỷ
   * được: socket nối được rồi (handler `connect` gọi `clearRealtimeRetry`) mà nó
   * vẫn chạy.
   */
  it("Q1-tm-r10: hẹn R10 KẾ TIẾP đặt trong lúc callback R10 đang chạy vẫn bị huỷ khi socket nối được ⇒ không connect() thêm", () => {
    noiDuoc();
    catTamDaXacNhan();
    const s = socketCu();
    s.connect.mockImplementationOnce(() => {
      tuChoiTam(s);
    });
    vi.advanceTimersByTime(1000);
    expect(soLanNoiLai(), "tiền đề: hẹn R10 đầu đã nối lại").toBe(1);

    noiDuoc();
    vi.advanceTimersByTime(NAM_PHUT);

    expect(soLanNoiLai()).toBe(1);
  });

  /**
   * Hẹn dựng lại sau `server_shutdown` đang chạy tự đặt hẹn KẾ TIẾP
   * (`attemptReconnect`). Callback xoá tham chiếu vô điều kiện ⇒ socket mới nối
   * được (handler `connect` huỷ hẹn dựng lại) mà vòng dựng lại vẫn chạy mãi.
   */
  it("Q1-tm-sd: server_shutdown ⇒ dựng socket mới ⇒ nối được ⇒ vòng dựng lại DỪNG (hẹn kế tiếp đã bị huỷ)", () => {
    noiDuoc();
    socketCu().fire("server_shutdown", { message: "restart" });
    vi.advanceTimersByTime(1000);
    expect(soLanIo(), "tiền đề: đã dựng socket mới").toBe(2);
    const moi = kho.sockets[1];
    noiDuoc(moi);
    const log = vi.spyOn(console, "log");

    vi.advanceTimersByTime(NAM_PHUT);

    const lanDungLai = log.mock.calls.filter((c) => String(c[0]).includes("Attempting reconnect"));
    expect(lanDungLai).toHaveLength(0);
  });
});

describe("Q-3 lượt 3 — bộ đếm cố ý đóng KHÔNG chặn bằng chứng rõ ràng `password-change`", () => {
  it("Q3-dc2 (đối chứng): gửi revalidate_auth ⇒ CÙNG socket, CÙNG phiên bị cắt tạm (bộ đếm đổi) ⇒ ACK 'Password change required' về sau ⇒ VẪN tới form đổi mật khẩu", () => {
    const ack = guiRevalidate();
    catTamDaXacNhan();
    expect(assign, "tiền đề: chưa điều hướng").not.toHaveBeenCalled();

    ack({ valid: false, reason: "Password change required" });

    expect(assign).toHaveBeenCalledWith("/settings?forced=true");
  });
});

describe("Q-5 lượt 3 — sự kiện của phiên cũ huỷ lượt hồi NGAY", () => {
  it.each<[string, (s: SocketGia) => void]>([
    ["password_change_required", (s) => s.fire("password_change_required")],
    ["disconnect 'io server disconnect'", (s) => s.fire("disconnect", "io server disconnect")],
  ])(
    "Q5d: lượt hồi bắt tay đang chờ, kỷ nguyên ĐỔI, socket nhận %s ⇒ NGAY LÚC ẤY: hẹn giờ hồi bị huỷ và tín hiệu đánh thức bị gỡ (không chờ hẹn giờ tới hạn)",
    (_ten, phat) => {
      const warn = vi.spyOn(console, "warn");
      tuChoi();
      expect(daHenHoi(warn), "tiền đề: lượt hồi đã được hẹn").toBe(true);
      sf.writeNewLoginEpoch(2);
      // Đếm hẹn giờ SAU lần ghi kỷ nguyên: jsdom tự hẹn một việc của chính nó khi
      // ghi localStorage (đo ở CI run 48907032366: 1 → 2 ngay sau lần ghi, không
      // phải mã của dịch vụ). Đếm trước lần ghi thì ca đỏ dù lượt hồi đã bị huỷ.
      const henTruoc = vi.getTimerCount();
      expect(henTruoc, "tiền đề: có hẹn giờ của lượt hồi").toBeGreaterThanOrEqual(1);
      const go = vi.spyOn(window, "removeEventListener");

      phat(socketCu());

      expect(vi.getTimerCount(), "hẹn giờ của lượt hồi phải bị huỷ NGAY").toBe(henTruoc - 1);
      expect(go.mock.calls.some(([loai]) => loai === "focus")).toBe(true);
    },
  );
});
