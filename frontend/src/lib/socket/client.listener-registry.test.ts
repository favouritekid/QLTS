// @vitest-environment jsdom
/**
 * Q-1 / Q-2 / Q-5 (Codex rà phần chênh lần 4, 12-12-2026) — SỔ listener nghiệp vụ của `socketService` (façade
 * `socket.on/off/onAny/offAny`) và nhánh 1b của `connect()`.
 *
 * Sổ: listener nghiệp vụ thuộc về DỊCH VỤ, không thuộc về một đối tượng socket —
 *  - `on()` gắn ngay vào socket hiện tại (nếu có); `connect()` gắn mọi mục trong sổ vào socket MỚI, đồng bộ, ngay sau `io()`;
 *  - dịch vụ bỏ socket (`disconnect()`, thay socket, nhánh 1b) ⇒ gỡ khỏi socket ấy;
 *  - `off()` gỡ khỏi sổ VÀ khỏi socket hiện tại; đăng ký trùng ⇒ gắn một lần;
 *  - sự kiện của socket thuộc phiên CŨ không tới listener (cổng `eventBelongsToCurrentSession`).
 * 1b: `connect()` gặp socket có sẵn mang dấu phiên CŨ ⇒ dọn nó như `disconnect()` rồi dựng socket mới; KHÔNG nối lại đối
 * tượng cũ; cờ chặn request bật ⇒ chỉ dọn, không dựng.
 *
 * Khung: `io()` trả một socket giả RIÊNG mỗi lần gọi; socket giả đếm handler theo tên sự kiện và listener `onAny` trên CHÍNH
 * nó. Module nạp MỚI mỗi ca (`vi.resetModules`) ⇒ sổ rỗng đầu mỗi ca. Khác `client.handshake-retry.test.ts`: `beforeEach`
 * KHÔNG mở socket — vài ca cần đăng ký TRƯỚC khi có socket nào. Mỗi ca canh MỘT bất biến.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import type { Mock } from "vitest";

/** Socket giả: đủ phần `SocketService` dùng, cộng `fire` để test phát sự kiện và hai bộ đếm. */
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
  /** Số handler đang gắn cho `event` trên CHÍNH đối tượng này (nội bộ + nghiệp vụ). */
  soHandler: (event: string) => number;
  /** Số listener `onAny` đang gắn trên CHÍNH đối tượng này. */
  soOnAny: () => number;
}

const kho = vi.hoisted(() => {
  type H = (...args: unknown[]) => void;
  // socket.io: listener `onAny` chỉ nhận gói máy chủ gửi, không nhận sự kiện dành riêng của client.
  const DANH_RIENG = new Set(["connect", "connect_error", "disconnect"]);
  const sockets: SocketGia[] = [];
  function tao(): SocketGia {
    const own = new Map<string, H[]>();
    const anyOwn: H[] = [];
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
      onAny: vi.fn((h: H) => {
        anyOwn.push(h);
      }),
      offAny: vi.fn((h?: H) => {
        if (!h) anyOwn.length = 0;
        else if (anyOwn.includes(h)) anyOwn.splice(anyOwn.indexOf(h), 1);
      }),
      connect: vi.fn(() => {
        s.active = true;
      }),
      disconnect: vi.fn(() => {
        s.active = false;
        s.connected = false;
      }),
      fire(event: string, ...args: unknown[]) {
        // Thứ tự như socket.io: listener `onAny` trước, listener theo tên sau.
        if (!DANH_RIENG.has(event)) for (const h of [...anyOwn]) h(event, ...args);
        for (const h of [...(own.get(event) ?? [])]) h(...args);
      },
      soHandler(event: string) {
        return own.get(event)?.length ?? 0;
      },
      soOnAny() {
        return anyOwn.length;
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
  toast: { error: () => undefined, success: () => undefined, warning: () => undefined, info: () => undefined },
}));

// Chuỗi kiểm phiên đi qua `api` thường — ở đây không chạm mạng.
vi.mock("@/lib/api/client", () => ({
  api: { get: () => Promise.resolve({ data: {} }) },
  SKIP_REPLAY_REAUTH: "qltsSkipReplayReauth",
}));

type ClientModule = typeof import("./client");
type FlagsModule = typeof import("@/lib/api/session-flags");

let m: ClientModule;
let sf: FlagsModule;

/** Sự kiện nghiệp vụ dùng để đo (tên có thật, payload giả). */
const SU_KIEN = "lead_assigned";

function soLanIo(): number {
  return kho.sockets.length;
}

function socketThu(i: number): SocketGia {
  const s = kho.sockets[i];
  expect(s, `chưa có socket thứ ${i + 1}`).toBeDefined();
  return s;
}

/** Mở socket qua dịch vụ; trả về socket vừa dựng. */
function moSocket(): SocketGia {
  const truoc = soLanIo();
  m.socketService.connect();
  expect(soLanIo(), "tiền đề: connect() dựng đúng MỘT socket").toBe(truoc + 1);
  return socketThu(truoc);
}

/** Tab khác đăng nhập (kỷ nguyên đổi) ⇒ dấu phiên GỐC của mọi socket đã mở thành CŨ. */
function phienDoi() {
  sf.writeNewLoginEpoch(2);
}

beforeEach(async () => {
  kho.sockets.length = 0;
  window.localStorage.clear();

  vi.resetModules();
  sf = await import("@/lib/api/session-flags");
  m = await import("./client");

  sf.setApiLoggedOut(false);
  sf.writeNewLoginEpoch(1);
  sf.markAuthenticatedSession();

  vi.useFakeTimers();
});

afterEach(() => {
  m.stopSessionVerifyChain();
  m.socketService.disconnect();
  vi.useRealTimers();
  sf.setApiLoggedOut(false);
});

describe("Sổ listener — gắn", () => {
  it("S1: đăng ký TRƯỚC khi có socket ⇒ đã gắn vào socket đầu tiên NGAY khi connect() trả về (chưa cần sự kiện nào)", () => {
    m.socket.on(SU_KIEN, () => undefined);

    const a = moSocket();

    expect(a.soHandler(SU_KIEN)).toBe(1);
  });

  it("S8: đăng ký khi ĐÃ có socket ⇒ gắn ngay vào socket hiện tại", () => {
    const a = moSocket();

    m.socket.on(SU_KIEN, () => undefined);

    expect(a.soHandler(SU_KIEN)).toBe(1);
  });

  it("S-dc (đối chứng): cùng phiên ⇒ sự kiện trên socket hiện tại tới listener đúng MỘT lần, kèm payload", () => {
    const nhan = vi.fn();
    m.socket.on(SU_KIEN, nhan);
    const a = moSocket();

    a.fire(SU_KIEN, { lead_id: 1 });

    expect(nhan.mock.calls).toEqual([[{ lead_id: 1 }]]);
  });
});

describe("Sổ listener — dịch vụ thay socket", () => {
  it("S2a: socket bị THAY (disconnect + connect) ⇒ listener gắn vào socket MỚI", () => {
    m.socket.on(SU_KIEN, () => undefined);
    moSocket();
    m.socketService.disconnect();

    const b = moSocket();

    expect(b.soHandler(SU_KIEN)).toBe(1);
  });

  it("S2b: socket bị THAY ⇒ listener bị GỠ khỏi socket CŨ", () => {
    m.socket.on(SU_KIEN, () => undefined);
    const a = moSocket();
    m.socketService.disconnect();

    moSocket();

    expect(a.soHandler(SU_KIEN)).toBe(0);
  });
});

describe("Sổ listener — gỡ và trùng", () => {
  it("S3a: off(event, handler) ⇒ gỡ khỏi socket HIỆN TẠI", () => {
    const h = () => undefined;
    m.socket.on(SU_KIEN, h);
    const a = moSocket();

    m.socket.off(SU_KIEN, h);

    expect(a.soHandler(SU_KIEN)).toBe(0);
  });

  it("S3b: off(event, handler) ⇒ gỡ khỏi SỔ — socket dựng sau đó không nhận listener ấy", () => {
    const h = () => undefined;
    m.socket.on(SU_KIEN, h);
    m.socket.off(SU_KIEN, h);

    const a = moSocket();

    expect(a.soHandler(SU_KIEN)).toBe(0);
  });

  it("S4: đăng ký TRÙNG (event, handler) khi đã có socket ⇒ gắn đúng MỘT lần", () => {
    const h = () => undefined;
    const a = moSocket();
    m.socket.on(SU_KIEN, h);
    expect(a.soHandler(SU_KIEN), "tiền đề: lần đăng ký đầu đã gắn vào socket hiện tại").toBe(1);

    m.socket.on(SU_KIEN, h);

    expect(a.soHandler(SU_KIEN)).toBe(1);
  });

  // S5a / S5b đăng ký SAU khi có socket: ca chỉ đo ngữ nghĩa của `off(event)`, không phụ thuộc đường gắn vào socket mới.
  it("S5a: off(event) KHÔNG kèm handler ⇒ gỡ MỌI listener nghiệp vụ của event", () => {
    const a = moSocket();
    m.socket.on(SU_KIEN, () => undefined);
    m.socket.on(SU_KIEN, () => undefined);
    expect(a.soHandler(SU_KIEN), "tiền đề: hai listener khác nhau cùng gắn").toBe(2);

    m.socket.off(SU_KIEN);

    expect(a.soHandler(SU_KIEN)).toBe(0);
  });

  it("S5b: off(event) KHÔNG kèm handler ⇒ KHÔNG gỡ handler NỘI BỘ của dịch vụ cho cùng event", () => {
    const a = moSocket();
    m.socket.on("server_shutdown", () => undefined);
    expect(a.soHandler("server_shutdown"), "tiền đề: handler nội bộ + listener nghiệp vụ").toBe(2);

    m.socket.off("server_shutdown");

    expect(a.soHandler("server_shutdown")).toBe(1);
  });
});

describe("Sổ listener — onAny", () => {
  it("S6a: onAny đăng ký trước ⇒ gắn vào socket mới ngay khi connect() trả về", () => {
    m.socket.onAny(() => undefined);

    const a = moSocket();

    expect(a.soOnAny()).toBe(1);
  });

  it("S6b: socket bị THAY ⇒ listener onAny bị GỠ khỏi socket CŨ", () => {
    m.socket.onAny(() => undefined);
    const a = moSocket();
    m.socketService.disconnect();

    moSocket();

    expect(a.soOnAny()).toBe(0);
  });

  it("S6c: offAny(handler) ⇒ gỡ khỏi socket hiện tại", () => {
    const h = () => undefined;
    m.socket.onAny(h);
    const a = moSocket();

    m.socket.offAny(h);

    expect(a.soOnAny()).toBe(0);
  });
});

describe("Sổ listener — cổng phiên", () => {
  it("S7: socket hiện tại mang dấu phiên CŨ (chưa bị thay) ⇒ sự kiện của nó KHÔNG tới listener nghiệp vụ", () => {
    const nhan = vi.fn();
    m.socket.on(SU_KIEN, nhan);
    const a = moSocket();
    phienDoi();
    expect(m.socketService.getSocket() as unknown, "tiền đề: socket phiên cũ vẫn là socket của dịch vụ").toBe(a);

    a.fire(SU_KIEN, { lead_id: 1 });

    expect(nhan).not.toHaveBeenCalled();
  });

  it("S7b: như S7, cho listener onAny", () => {
    const nhan = vi.fn();
    m.socket.onAny(nhan);
    const a = moSocket();
    phienDoi();

    a.fire(SU_KIEN, { lead_id: 1 });

    expect(nhan).not.toHaveBeenCalled();
  });
});

describe("1b — connect() gặp socket có sẵn", () => {
  it("B1: socket có sẵn ĐÃ NỐI nhưng mang dấu phiên CŨ ⇒ connect() dựng socket MỚI và nó là socket của dịch vụ", () => {
    const a = moSocket();
    a.connected = true;
    phienDoi();

    m.socketService.connect();

    expect(soLanIo()).toBe(2);
    expect(m.socketService.getSocket() as unknown).toBe(socketThu(1));
  });

  it("B2a: socket phiên CŨ bị ngắt", () => {
    const a = moSocket();
    a.connected = true;
    phienDoi();

    m.socketService.connect();

    expect(a.disconnect).toHaveBeenCalled();
  });

  it("B2b: socket phiên CŨ KHÔNG được nối lại", () => {
    const a = moSocket();
    phienDoi();

    m.socketService.connect();
    vi.advanceTimersByTime(5 * 60_000);

    expect(a.connect).not.toHaveBeenCalled();
  });

  it("B3: nhánh 1b gỡ listener nghiệp vụ khỏi socket phiên CŨ", () => {
    m.socket.on(SU_KIEN, () => undefined);
    const a = moSocket();
    phienDoi();

    m.socketService.connect();

    expect(a.soHandler(SU_KIEN)).toBe(0);
  });

  it("B4 (đối chứng): socket có sẵn đã nối, CÙNG phiên ⇒ connect() giữ nguyên, không dựng thêm", () => {
    const a = moSocket();
    a.connected = true;

    m.socketService.connect();

    expect(soLanIo()).toBe(1);
    expect(m.socketService.getSocket() as unknown).toBe(a);
  });

  it("B5: dấu phiên CŨ và cờ chặn request BẬT ⇒ connect() KHÔNG dựng socket nào", () => {
    const a = moSocket();
    a.connected = true;
    phienDoi();
    sf.setApiLoggedOut(true);

    m.socketService.connect();

    expect(soLanIo()).toBe(1);
  });

  /**
   * Codex rà phần chênh lần 5 (Q-1 CHẶN): cổng cờ chỉ nằm trong nhánh "có socket" thì lần gọi ĐẦU dọn A rồi trả về,
   * còn lần gọi THỨ HAI (`this.socket` đã `null`) đi thẳng tới `io()`. Cờ giữ bật suốt hai lần gọi.
   */
  it("B5b: dấu phiên CŨ, cờ chặn BẬT suốt HAI lần gọi connect() ⇒ số lần io() đứng yên", () => {
    const a = moSocket();
    a.connected = true;
    phienDoi();
    sf.setApiLoggedOut(true);

    m.socketService.connect();
    m.socketService.connect();

    expect(soLanIo()).toBe(1);
  });

  /** Lối không có socket nào: hẹn 0–5 s của SocketHandler, hẹn dựng lại sau server_shutdown — cờ bật thì không dựng. */
  it("B5c: chưa có socket nào, cờ chặn BẬT ⇒ connect() KHÔNG dựng", () => {
    sf.setApiLoggedOut(true);

    m.socketService.connect();

    expect(soLanIo()).toBe(0);
  });

  /** Cổng cờ chặn KHÔNG được đứng trước bước dọn: socket phiên cũ vẫn phải được dọn dù không dựng mới. */
  it("B5d: dấu phiên CŨ và cờ chặn BẬT ⇒ connect() vẫn DỌN socket phiên cũ (chỉ không dựng mới)", () => {
    const a = moSocket();
    a.connected = true;
    phienDoi();
    sf.setApiLoggedOut(true);

    m.socketService.connect();

    expect(a.disconnect).toHaveBeenCalled();
  });
});
