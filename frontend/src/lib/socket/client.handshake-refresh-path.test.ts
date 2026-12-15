// @vitest-environment jsdom
/**
 * Codex rà mã 11-12-2026, S-5 — H3e phải kiểm được ĐƯỜNG THẬT từ một lần làm mới
 * phiên tới socket đang nằm chờ (gói socket sau đăng nhập, phần B).
 *
 * Vì sao tách khỏi `client.handshake-retry.test.ts`: ở tệp đó `refresh.ts` bị
 * mock bằng `importActual` trong factory, còn `beforeEach` gọi
 * `vi.resetModules()` rồi nạp lại `refresh-completion.ts` cho socket ⇒ lần làm
 * mới thật và socket có thể nghe HAI bản `refresh-completion.ts` khác nhau.
 * Khi ấy H3e xanh không chứng minh gì: ở CI 11-12 hai bản phá b05 (phát thông
 * báo ở chỗ ghi mốc throttle) và b07 (mốc throttle làm tín hiệu) vẫn để H3e xanh.
 *
 * Tệp này KHÔNG mock `refresh.ts` lẫn `refresh-completion.ts`. Sau MỘT lần
 * `vi.resetModules()`, `session-flags`, `refresh` và `socket/client` được nạp
 * cùng một lượt ⇒ `refresh.ts` (nơi phát) và `client.ts` (người nghe) dùng chung
 * ĐÚNG MỘT bản `refresh-completion.ts`. Chỉ thay: socket.io (socket giả),
 * `sonner`, store, `api` (chuỗi kiểm phiên) và mạng (`axios.post`).
 *
 * Hai ca, CÙNG một khung (bị từ chối ⇒ thử một lần ⇒ bị từ chối lại ⇒ nằm chờ ⇒
 * một lần làm mới THẬT trên nhật ký IndexedDB giả):
 *  - H3e: lần làm mới đi qua chỗ ghi mốc throttle rồi HỎNG ghi kết quả
 *    (`ambiguous / write-failed`) ⇒ socket KHÔNG nối thêm lần nào;
 *  - H3e-dc (đối chứng): lần làm mới THÀNH CÔNG ⇒ CHÍNH socket ấy nối thêm ĐÚNG
 *    MỘT lần. Không có ca này thì H3e xanh có thể chỉ vì socket không nghe được
 *    gì từ lần làm mới.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import type { Mock } from "vitest";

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
  function tao(): SocketGia {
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
  return { sockets, tao };
});
vi.mock("socket.io-client", () => ({ io: vi.fn(() => kho.tao()) }));

vi.mock("@/lib/stores/auth.store", () => ({
  useAuthStore: { getState: () => ({ logout: () => undefined }) },
}));

vi.mock("sonner", () => ({
  toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

// Chuỗi kiểm phiên (sau cắt tạm) đi qua `api` thường — ở đây chỉ cần nó không
// chạm mạng. KHÔNG mock `@/lib/api/refresh` hay `@/lib/api/refresh-completion`.
vi.mock("@/lib/api/client", () => ({
  api: { get: () => Promise.resolve({ data: {} }) },
  SKIP_REPLAY_REAUTH: "qltsSkipReplayReauth",
}));

type ClientModule = typeof import("./client");
type FlagsModule = typeof import("@/lib/api/session-flags");
type RefreshModule = typeof import("@/lib/api/refresh");

let m: ClientModule;
let sf: FlagsModule;
let lamMoi: RefreshModule;

const LY_DO_TU_CHOI = "Connection refused by server";

const locationGia = {
  pathname: "/leads",
  search: "",
  assign: vi.fn(),
  replace: vi.fn(),
  get href() {
    return "http://localhost:3000/leads";
  },
  set href(_value: string) {
    // Ca ở tệp này không điều hướng; gán thì bỏ qua.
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

/** Các tín hiệu KHÔNG được tự cấp lượt: `connect()` của dashboard, `focus`, `visibilitychange`. */
function danhThuc() {
  m.socket.connect();
  window.dispatchEvent(new Event("focus"));
  document.dispatchEvent(new Event("visibilitychange"));
}

function choThat(ms: number) {
  return new Promise<void>((r) => setTimeout(r, ms));
}

/**
 * KHUNG CHUNG của hai ca: bị từ chối ⇒ phần B thử một lần (đồng hồ giả) ⇒ bị từ
 * chối lại ⇒ NẰM CHỜ thông báo hoàn tất. Rồi chuyển sang đồng hồ thật cho đường
 * làm mới thật (IndexedDB giả, khoá), rải giờ cố định 0 ⇒ một lượt được cấp
 * (đúng hay sai) chạy ngay ở vòng hẹn giờ kế tiếp. Trả spy `axios.post` (POST
 * thành công: cookie sang thế hệ mới).
 */
async function namChoRoiChuanBiLamMoi() {
  tuChoi();
  vi.advanceTimersByTime(m.HANDSHAKE_FIRST_RETRY_MIN_MS + m.HANDSHAKE_FIRST_RETRY_SPREAD_MS);
  expect(soLanNoiLai(), "lần thử đầu phải chạy").toBe(1);
  tuChoi();

  vi.useRealTimers();
  vi.spyOn(Math, "random").mockReturnValue(0);
  const axios = (await import("axios")).default;
  return vi.spyOn(axios, "post").mockImplementation(async () => {
    document.cookie = "csrf_token=gen-sau-rotate; path=/";
    return {} as never;
  });
}

/**
 * Lần ghi `put` thứ `nth` trở đi của IndexedDB giả HỎNG. Chặn ở prototype vì
 * `selectJournalStore()` dựng store mới mỗi lần (khuôn của
 * `refresh.outcome-matrix.test.ts`, `refresh-completion.test.ts`).
 */
async function hongGhiTuLan(nth: number) {
  // prettier-ignore
  // @ts-expect-error — package có `.d.ts` cho đường dẫn này nhưng `exports` không phơi ra
  const { default: FDBObjectStore } = await import("fake-indexeddb/lib/FDBObjectStore");
  let soLanGhi = 0;
  const putThat = FDBObjectStore.prototype.put;
  vi.spyOn(FDBObjectStore.prototype, "put").mockImplementation(function (
    this: unknown,
    ...args: unknown[]
  ) {
    soLanGhi += 1;
    if (soLanGhi >= nth) throw new Error("ghi hỏng");
    return (putThat as (...a: unknown[]) => unknown).apply(this, args);
  } as never);
}

beforeEach(async () => {
  kho.sockets.length = 0;
  window.localStorage.clear();
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: locationGia,
  });
  setVisibility("visible");

  // MỘT lần reset, rồi nạp cả ba cùng lượt: `client.ts` và `refresh.ts` dùng
  // chung đúng bản `refresh-completion.ts` của lượt này.
  vi.resetModules();
  sf = await import("@/lib/api/session-flags");
  lamMoi = await import("@/lib/api/refresh");
  m = await import("./client");
  const harness = await import("@/lib/api/refresh-coordination/test-harness");
  harness.installFakeIdb();
  harness.installWebLocks();

  sf.setApiLoggedOut(false);
  sf.writeNewLoginEpoch(1);
  sf.markAuthenticatedSession();
  document.cookie = "csrf_token=gen-cu; path=/";

  vi.useFakeTimers();
  // Mở socket (dấu phiên của nó chụp ngay trước `io()` — B1).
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

describe("H3e — làm mới HỎNG không cấp lượt (đường làm mới THẬT, chung MỘT bản module)", () => {
  it("H3e: làm mới đi qua chỗ ghi mốc throttle rồi HỎNG ghi kết quả (ambiguous / write-failed) ⇒ socket đang nằm chờ KHÔNG nối thêm lần nào", async () => {
    const post = await namChoRoiChuanBiLamMoi();
    // put #1 = giành khoá, #2 = in-flight, #3 = ghi kết quả ⇒ hỏng từ #3.
    await hongGhiTuLan(3);

    const loi = await lamMoi.refreshAccessToken().then(
      () => null,
      (e: unknown) => e,
    );

    // Tiền đề: ĐÃ POST, ĐÃ ghi mốc throttle, rồi hỏng ở bước ghi kết quả.
    expect(post).toHaveBeenCalledTimes(1);
    expect((loi as { outcome?: unknown } | null)?.outcome).toEqual({
      kind: "ambiguous",
      reason: "write-failed",
    });
    expect(sf.readThrottleAt()).not.toBeNull();
    await choThat(100);
    danhThuc();
    await choThat(100);

    expect(soLanNoiLai()).toBe(1);
    expect(soLanIo()).toBe(1);
  });

  it("H3e-dc (đối chứng): CÙNG khung, lần làm mới THÀNH CÔNG ⇒ CHÍNH socket đang nằm chờ nối thêm ĐÚNG MỘT lần", async () => {
    const post = await namChoRoiChuanBiLamMoi();

    await lamMoi.refreshAccessToken();

    // Tiền đề: cùng đường với H3e (POST, mốc throttle), chỉ khác bước ghi kết quả.
    expect(post).toHaveBeenCalledTimes(1);
    expect(sf.readThrottleAt()).not.toBeNull();
    await vi.waitFor(() => expect(soLanNoiLai()).toBe(2), { timeout: 2000, interval: 10 });
    await choThat(100);
    danhThuc();
    await choThat(100);

    expect(soLanNoiLai()).toBe(2);
    expect(soLanIo()).toBe(1);
  });
});
