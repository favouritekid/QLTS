// @vitest-environment jsdom
/**
 * Gói C lượt 3 · R10 (owner 26-11-2026) — server BÁO lý do trước khi cắt.
 *
 * Hợp đồng cố định với backend: ngay trước khi worker suy giảm (Redis mất) cắt
 * từng socket, server phát `realtime_suspended` `{"reason": "redis_unavailable"}`
 * tới chính socket đó. Client bật một cờ MỘT LẦN, sống tối đa 10 s:
 *  - lần ngắt kế tiếp là "io server disconnect" khi cờ còn ⇒ lỗi TẠM: không
 *    chặn request, không điều hướng, không dọn gì; tự nối lại (lùi dần);
 *  - không có sự kiện / quá 10 s / lý do lạ / cờ đã bị tiêu ⇒ đi §6.3 như cũ
 *    (chặn request + `/session-refresh`) — một lần cắt vì thu hồi phiên không
 *    bao giờ được coi là Redis chập.
 *
 * Mỗi ca chỉ vi phạm MỘT bất biến.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

// Codex P-3 (rà phần chênh 11-12-2026): mỗi lần `io()` trả một socket giả MỚI —
// như socket.io-client thật (namespace đã có ⇒ Manager mới). Một đối tượng dùng
// chung qua mọi ca sẽ mang dấu "cố ý đóng" của `afterEach` sang ca sau. Mọi
// socket giả mặc định cùng ghi handler vào MỘT sổ `handlers` ⇒ `fire()` luôn tới
// socket do lần `io()` GẦN NHẤT dựng.
const gia = vi.hoisted(() => {
  const handlers = {} as Record<string, (...args: unknown[]) => void>;
  function tao() {
    return {
      connected: false,
      // socket.io: lỗi ĐƯỜNG TRUYỀN ("xhr poll error") giữ `active` = true (nó tự
      // nối lại) ⇒ phần tự lành bắt tay (gói socket sau đăng nhập) không nhận lo,
      // bộ đếm 5 lần cũ vẫn chạy — đúng ca V1-2 bên dưới.
      active: true,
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

// R22: ca "hai tab" cần mỗi tab một socket riêng — xếp sẵn vào hàng đợi, `io()`
// lấy lần lượt; hàng rỗng thì dựng một socket giả mặc định MỚI như mọi ca khác.
const hangSocket = vi.hoisted(() => [] as unknown[]);
vi.mock("socket.io-client", () => ({
  io: vi.fn(() => {
    const xepSan = hangSocket.shift();
    if (xepSan !== undefined) return xepSan;
    const s = gia.tao();
    gia.moiNhat = s;
    return s;
  }),
}));

type SocketGia = ReturnType<typeof gia.tao>;
/** Socket giả của ca đang chạy (do `socketService.connect()` trong `beforeEach` dựng). */
let fakeSocket: SocketGia;

/** Một socket giả có sổ handler RIÊNG (cho ca hai tab). */
function taoSocketGia() {
  const own: Record<string, (...args: unknown[]) => void> = {};
  const socket = {
    connected: false,
    on: (event: string, h: (...args: unknown[]) => void) => {
      own[event] = h;
    },
    emit: () => undefined,
    disconnect: () => undefined,
    connect: () => undefined,
    io: { opts: {} as Record<string, unknown> },
  };
  return {
    socket,
    fire(event: string, ...args: unknown[]) {
      const h = own[event];
      if (typeof h !== "function") throw new Error(`tab giả không có handler "${event}"`);
      h(...args);
    },
  };
}

const authStore = vi.hoisted(() => ({ logout: vi.fn() }));
vi.mock("@/lib/stores/auth.store", () => ({
  useAuthStore: { getState: () => authStore },
}));

const toastInfo = vi.hoisted(() => vi.fn());
const toastError = vi.hoisted(() => vi.fn());
vi.mock("sonner", () => ({
  toast: { error: toastError, success: vi.fn(), warning: vi.fn(), info: toastInfo },
}));

// R15: yêu cầu kiểm phiên đi qua `api` thường. Ở tệp này chỉ cần đếm nó;
// chuỗi thật 401 → refresh → force_login nằm ở `client.realtime-verify.test.ts`.
const apiGet = vi.hoisted(() => vi.fn(() => Promise.resolve({ data: {} })));
vi.mock("@/lib/api/client", () => ({
  api: { get: apiGet },
  // R27: yêu cầu kiểm phiên gắn cờ này để interceptor không tự đi lối reauth.
  SKIP_REPLAY_REAUTH: "qltsSkipReplayReauth",
}));

import { io } from "socket.io-client";
import {
  socketService,
  REALTIME_SUSPENDED_MESSAGE,
  REALTIME_SUSPENDED_WINDOW_MS,
  REALTIME_VERIFY_MIN_INTERVAL_MS,
  REALTIME_VERIFY_JITTER_MS,
  REALTIME_REVERIFY_DELAY_MS,
  REALTIME_REVERIFY_JITTER_MS,
  REALTIME_REVERIFY_MAX_ATTEMPTS,
  REALTIME_COALESCE_JITTER_MS,
  REALTIME_SPARSE_VERIFY_MS,
  REALTIME_SPARSE_VERIFY_JITTER_MS,
  REALTIME_FOCUS_VERIFY_JITTER_MS,
  classifySessionVerifyFailure,
  stopSessionVerifyChain,
} from "./client";
import {
  isApiLoggedOut,
  markAuthenticatedSession,
  setApiLoggedOut,
  writeNewLoginEpoch,
  writeSessionVerifyAt,
  LOGIN_EPOCH_KEY,
} from "@/lib/api/session-flags";
import { handleLoginEpochStorageEvent } from "@/lib/auth/login-epoch-listener";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { markSessionKeptAlive } from "@/lib/api/refresh";

const assign = vi.fn();
const locationGia = { pathname: "/leads", search: "", href: "", assign };

function fire(event: string, ...args: unknown[]) {
  const h = handlers[event];
  expect(h, `SocketService không đăng ký handler "${event}"`).toBeTypeOf("function");
  h(...args);
}

const SUSPENDED = { reason: "redis_unavailable" };

/** Đã đi lối §6.3: chặn request + sang /session-refresh. */
function daDiLoi63() {
  expect(isApiLoggedOut()).toBe(true);
  expect(assign).toHaveBeenCalledTimes(1);
  expect(assign).toHaveBeenCalledWith("/session-refresh?redirect=%2Fleads");
}

/** Đã đi lối TẠM của R10: không chặn, không điều hướng, không dọn. */
function daDiLoiTam() {
  expect(isApiLoggedOut()).toBe(false);
  expect(assign).not.toHaveBeenCalled();
  expect(locationGia.href).toBe("");
  expect(authStore.logout).not.toHaveBeenCalled();
  expect(toastError).not.toHaveBeenCalled();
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
  fire("connect");
});

afterEach(() => {
  // R29: chuỗi kiểm phiên KHÔNG còn chết theo `disconnect()` — phải dừng
  // tường minh, nếu không lịch của ca này chạy sang ca sau.
  stopSessionVerifyChain();
  socketService.disconnect();
  vi.useRealTimers();
  setApiLoggedOut(false);
});

describe("realtime_suspended rồi server cắt ⇒ lỗi TẠM", () => {
  it("không chặn request, không điều hướng, không dọn store", () => {
    fire("realtime_suspended", SUSPENDED);
    fire("disconnect", "io server disconnect");

    daDiLoiTam();
  });

  it("tự nối lại CHÍNH socket hiện có sau 1 s (không dựng socket mới)", () => {
    fire("realtime_suspended", SUSPENDED);
    fire("disconnect", "io server disconnect");

    expect(fakeSocket.connect).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1000);
    expect(fakeSocket.connect).toHaveBeenCalledTimes(1);
    expect(io).toHaveBeenCalledTimes(1);
  });

  it("hiện ĐÚNG câu 6.2 owner đã duyệt, một lần", () => {
    fire("realtime_suspended", SUSPENDED);
    fire("disconnect", "io server disconnect");

    expect(toastInfo).toHaveBeenCalledTimes(1);
    expect(toastInfo.mock.calls[0][0]).toBe(
      "Tạm mất cập nhật trực tiếp — trang vẫn dùng được; tải lại trang để xem số mới.",
    );
  });

  it("cờ còn hiệu lực ngay trước mốc 10 s", () => {
    fire("realtime_suspended", SUSPENDED);
    vi.advanceTimersByTime(REALTIME_SUSPENDED_WINDOW_MS - 1);
    fire("disconnect", "io server disconnect");

    daDiLoiTam();
  });
});

describe("KHÔNG có bằng chứng hợp lệ ⇒ §6.3 như cũ", () => {
  it("cắt mà không có sự kiện", () => {
    fire("disconnect", "io server disconnect");

    daDiLoi63();
  });

  it("sự kiện tới rồi QUÁ 10 s mới cắt", () => {
    fire("realtime_suspended", SUSPENDED);
    vi.advanceTimersByTime(REALTIME_SUSPENDED_WINDOW_MS + 1);
    fire("disconnect", "io server disconnect");

    daDiLoi63();
  });

  it.each<[string, unknown]>([
    ["lý do lạ", { reason: "maintenance" }],
    ["lý do gần giống", { reason: "Redis_unavailable" }],
    ["lý do sai kiểu", { reason: 1 }],
    ["payload rỗng", {}],
    ["không payload", undefined],
    ["payload null", null],
    ["payload là chuỗi đúng lý do", "redis_unavailable"],
  ])("sự kiện với %s ⇒ không bật cờ", (_label, payload) => {
    fire("realtime_suspended", payload);
    fire("disconnect", "io server disconnect");

    daDiLoi63();
  });
});

describe("cờ MỘT LẦN", () => {
  it("lần cắt thứ hai (không có sự kiện mới) ⇒ §6.3", () => {
    fire("realtime_suspended", SUSPENDED);
    fire("disconnect", "io server disconnect");
    daDiLoiTam();

    vi.advanceTimersByTime(1000); // nối lại
    fire("connect");
    fire("disconnect", "io server disconnect");

    daDiLoi63();
  });

  it("ngắt vì lý do KHÁC cũng tiêu cờ ⇒ lần server cắt sau đó ⇒ §6.3", () => {
    fire("realtime_suspended", SUSPENDED);
    fire("disconnect", "transport close");
    fire("disconnect", "io server disconnect");

    daDiLoi63();
  });
});

describe("bắt tay bị từ chối \"Realtime temporarily unavailable\" ⇒ cứ thử lại", () => {
  it("thử lại không giới hạn (quá mốc 5 lần cũ), lùi dần, không đăng xuất", () => {
    const lanThu: number[] = [];
    for (let i = 0; i < 8; i++) {
      fire("connect_error", new Error("Realtime temporarily unavailable"));
      const truoc = fakeSocket.connect.mock.calls.length;
      vi.advanceTimersByTime(30_000);
      lanThu.push(fakeSocket.connect.mock.calls.length - truoc);
    }

    // Mỗi lần bị từ chối đều sinh đúng MỘT lần thử lại — kể cả lần thứ 6–8.
    expect(lanThu).toEqual([1, 1, 1, 1, 1, 1, 1, 1]);
    expect(fakeSocket.disconnect).not.toHaveBeenCalled();
    daDiLoiTam();
  });

  it("lùi dần: lần đầu sau 1 s, lần hai sau 2 s", () => {
    fire("connect_error", new Error("Realtime temporarily unavailable"));
    vi.advanceTimersByTime(999);
    expect(fakeSocket.connect).toHaveBeenCalledTimes(0);
    vi.advanceTimersByTime(1);
    expect(fakeSocket.connect).toHaveBeenCalledTimes(1);

    fire("connect_error", new Error("Realtime temporarily unavailable"));
    vi.advanceTimersByTime(1999);
    expect(fakeSocket.connect).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(1);
    expect(fakeSocket.connect).toHaveBeenCalledTimes(2);
  });

  it("đăng xuất (disconnect chủ động) ⇒ dừng vòng thử lại", () => {
    fire("connect_error", new Error("Realtime temporarily unavailable"));
    socketService.disconnect();
    vi.advanceTimersByTime(30_000);

    expect(fakeSocket.connect).not.toHaveBeenCalled();
  });
});

describe("R15/R18/R22 — đường tạm vẫn XÁC MINH phiên", () => {
  beforeEach(() => {
    // Mốc gom giữa tab nằm ở localStorage — mỗi ca bắt đầu sạch.
    window.localStorage.clear();
    // Jitter cố định ở giữa khoảng (0.5): đếm số lần kiểm theo từng nhịp
    // không được phụ thuộc may rủi. An toàn ở tệp này vì không có request thật
    // (`api` và socket.io đều giả) — tệp realtime-verify thì KHÔNG làm vậy.
    vi.spyOn(Math, "random").mockReturnValue(0.5);
  });

  /** Cho jitter của lần kiểm đầu trôi qua và chuỗi promise của nó chạy hết. */
  async function choKiemDau() {
    await vi.advanceTimersByTimeAsync(REALTIME_VERIFY_JITTER_MS);
  }

  /** Một nhịp kiểm lại tối đa (trễ + jitter). */
  async function choKiemLai() {
    await vi.advanceTimersByTimeAsync(REALTIME_REVERIFY_DELAY_MS + REALTIME_REVERIFY_JITTER_MS);
  }

  const loi = (status?: number) =>
    status === undefined
      ? { isAxiosError: true, message: "Network Error" }
      : { isAxiosError: true, response: { status } };

  it("cắt tạm ⇒ (sau jitter) gọi ĐÚNG MỘT GET /api/users/me qua api thường", async () => {
    fire("realtime_suspended", SUSPENDED);
    fire("disconnect", "io server disconnect");
    await choKiemDau();

    expect(apiGet).toHaveBeenCalledTimes(1);
    expect(apiGet).toHaveBeenCalledWith("/api/users/me", { qltsSkipReplayReauth: true });
  });

  it("cắt KHÔNG có thông báo (§6.3) ⇒ không gọi kiểm phiên ở đây (đã có /session-refresh)", async () => {
    fire("disconnect", "io server disconnect");
    await choKiemLai();

    expect(apiGet).not.toHaveBeenCalled();
  });

  describe("R18 — 401 SAU khi interceptor đã refresh + gửi lại ⇒ phiên chết", () => {
    it("401 không cờ giữ phiên ⇒ dọn state + /login?force_login=true, không kiểm lại", async () => {
      apiGet.mockImplementation(() => Promise.reject(loi(401)));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      expect(isApiLoggedOut()).toBe(true);
      expect(authStore.logout).toHaveBeenCalledTimes(1);
      expect(locationGia.href).toBe(
        "/login?force_login=true&reason=session_expired&redirect=%2Fleads",
      );

      await choKiemLai();
      await choKiemLai();
      expect(apiGet).toHaveBeenCalledTimes(1);
    });

    it("401 CÓ cờ giữ phiên (refresh hỏng tạm) ⇒ KHÔNG đăng xuất, kiểm lại sau", async () => {
      apiGet.mockImplementationOnce(() => Promise.reject(markSessionKeptAlive(loi(401))));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      daDiLoiTam();
      await choKiemLai();
      expect(apiGet).toHaveBeenCalledTimes(2);
    });
  });

  describe("R18 — hỏng tạm ⇒ kiểm lại ~60 s có jitter, tối đa 5 lần, không bao giờ đăng xuất", () => {
    it("503 liên tục ⇒ 1 + 5 lần NHANH, rồi sang pha THƯA (R28), không bao giờ đăng xuất", async () => {
      apiGet.mockImplementation(() => Promise.reject(loi(503)));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).toHaveBeenCalledTimes(1);

      for (let lan = 1; lan <= REALTIME_REVERIFY_MAX_ATTEMPTS; lan++) {
        await choKiemLai();
        expect(apiGet).toHaveBeenCalledTimes(1 + lan);
      }

      // Hết pha nhanh: nhịp kế tiếp KHÔNG tới sau ~60 s nữa…
      await choKiemLai();
      expect(apiGet).toHaveBeenCalledTimes(1 + REALTIME_REVERIFY_MAX_ATTEMPTS);

      // …mà theo pha thưa (~5 phút + jitter), và KHÔNG dừng.
      for (let lan = 1; lan <= 3; lan++) {
        await vi.advanceTimersByTimeAsync(REALTIME_SPARSE_VERIFY_MS + REALTIME_SPARSE_VERIFY_JITTER_MS);
        expect(apiGet).toHaveBeenCalledTimes(1 + REALTIME_REVERIFY_MAX_ATTEMPTS + lan);
      }
      daDiLoiTam();
    });

    it("kiểm lại KHÔNG sớm hơn 60 s", async () => {
      apiGet.mockImplementation(() => Promise.reject(loi(503)));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      await vi.advanceTimersByTimeAsync(REALTIME_REVERIFY_DELAY_MS - REALTIME_VERIFY_JITTER_MS - 1);
      expect(apiGet).toHaveBeenCalledTimes(1);
    });

    it("mạng đứt ⇒ cũng kiểm lại; lần kiểm lại 200 ⇒ hết đợt", async () => {
      apiGet.mockImplementationOnce(() => Promise.reject(loi()));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      await choKiemLai();
      expect(apiGet).toHaveBeenCalledTimes(2);

      await vi.advanceTimersByTimeAsync(10 * 60_000);
      expect(apiGet).toHaveBeenCalledTimes(2);
      daDiLoiTam();
    });
  });

  describe("R22 — gom giữa lần cắt, giữa tab, và qua disconnect()", () => {
    it("Redis chập chờn: cắt tạm lần hai trong 30 s ⇒ KHÔNG gọi ngay, nhưng KIỂM BÙ sau khoảng gom (R26)", async () => {
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      vi.advanceTimersByTime(1000);
      fire("connect");

      vi.advanceTimersByTime(REALTIME_VERIFY_MIN_INTERVAL_MS - 2 * REALTIME_VERIFY_JITTER_MS - 1000);
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      expect(apiGet).toHaveBeenCalledTimes(1);

      // Lần cắt thứ hai có thể là thu hồi — không được bỏ rơi: kiểm bù.
      await vi.advanceTimersByTimeAsync(REALTIME_VERIFY_MIN_INTERVAL_MS + REALTIME_COALESCE_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2);
    });

    it("cắt tạm lần hai SAU 30 s ⇒ được kiểm lại một lần", async () => {
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      vi.advanceTimersByTime(REALTIME_VERIFY_MIN_INTERVAL_MS);
      fire("connect");

      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      expect(apiGet).toHaveBeenCalledTimes(2);
    });

    it("mốc SỐNG QUA disconnect() + connect() lại trong cùng một đợt mất", async () => {
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).toHaveBeenCalledTimes(1);

      socketService.disconnect();
      socketService.connect();
      fire("connect");
      vi.advanceTimersByTime(5000);
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      expect(apiGet).toHaveBeenCalledTimes(1);
    });

    it("tab KHÁC đang kiểm (mốc `pending` trong localStorage) ⇒ tab này KHÔNG gửi ngay", async () => {
      writeSessionVerifyAt(Date.now() - 5000);
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      expect(apiGet).not.toHaveBeenCalled();
    });

    /** Codex Q3, kịch bản 1. */
    it("Q3-1: tab A ghi mốc rồi ĐÓNG trước khi có kết quả ⇒ tab B vẫn tự kiểm sau mốc + khoảng gom", async () => {
      const mocA = Date.now();
      writeSessionVerifyAt(mocA);
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).not.toHaveBeenCalled();

      // A không bao giờ ghi kết quả. B không được im lặng mãi.
      await vi.advanceTimersByTimeAsync(
        mocA + REALTIME_VERIFY_MIN_INTERVAL_MS + REALTIME_COALESCE_JITTER_MS - Date.now(),
      );
      expect(apiGet).toHaveBeenCalledTimes(1);
    });

    /** Codex Q3, kịch bản 2. */
    it("Q3-2: một tab — 503 đã hẹn kiểm lại, socket nối rồi bị cắt lần hai trong 30 s ⇒ KHÔNG mất lịch, KHÔNG reset ngân sách", async () => {
      apiGet.mockImplementation(() => Promise.reject(loi(503)));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).toHaveBeenCalledTimes(1);

      // Nối lại rồi bị cắt lần hai, vẫn trong 30 s từ lần kiểm đầu.
      vi.advanceTimersByTime(1000);
      fire("connect");
      vi.advanceTimersByTime(15_000);
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).toHaveBeenCalledTimes(1);

      // Lịch kiểm lại cũ vẫn còn: đủ 5 lần nhanh…
      for (let lan = 1; lan <= REALTIME_REVERIFY_MAX_ATTEMPTS; lan++) {
        await choKiemLai();
        expect(apiGet).toHaveBeenCalledTimes(1 + lan);
      }
      // …và KHÔNG thêm lần nhanh nào (ngân sách không bị đặt lại bởi lần cắt hai).
      await choKiemLai();
      expect(apiGet).toHaveBeenCalledTimes(1 + REALTIME_REVERIFY_MAX_ATTEMPTS);
      daDiLoiTam();
    });

    /**
     * Codex V1, kịch bản 1 (R29). Tab A có một lần kiểm bắt đầu TRƯỚC thu hồi,
     * phản hồi 200 tới muộn. Bản `1233aa5f` để B tin "ok" ấy rồi dừng. Nay
     * giữa tab chỉ còn MỐC THỜI GIAN: mốc của A chỉ làm CHẬM lần thử của B,
     * không bao giờ dừng chuỗi của B.
     */
    it("V1-1: lần kiểm muộn của tab A KHÔNG dừng chuỗi của B — chỉ làm chậm lần thử kế tiếp", async () => {
      apiGet.mockImplementation(() => Promise.reject(loi(503)));
      const t0 = Date.now();
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).toHaveBeenCalledTimes(1);

      // Ngay trước lượt kiểm lại của B (hẹn ở ~t0 + 68,5 s), tab A ghi mốc lần thử.
      await vi.advanceTimersByTimeAsync(t0 + 60_000 - Date.now());
      writeSessionVerifyAt(Date.now());

      // Tới giờ hẹn cũ: B bị giãn (mốc của A < 30 s) ⇒ chưa gửi…
      await vi.advanceTimersByTimeAsync(15_000);
      expect(apiGet).toHaveBeenCalledTimes(1);

      // …nhưng KHÔNG bị dừng: gửi sau mốc + khoảng giãn + jitter.
      await vi.advanceTimersByTimeAsync(REALTIME_VERIFY_MIN_INTERVAL_MS + REALTIME_COALESCE_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2);
      daDiLoiTam();
    });

    it("mốc ở TƯƠNG LAI (lệch đồng hồ) ⇒ không tin, vẫn kiểm", async () => {
      writeSessionVerifyAt(Date.now() + 60 * 60_000);
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      expect(apiGet).toHaveBeenCalledTimes(1);
    });

    it("HAI tab độc lập cùng nhận một lần cắt tạm ⇒ lần đầu chỉ MỘT gửi; tab kia GIÃN ra rồi TỰ kiểm (R29)", async () => {
      // Hai bản module (`vi.resetModules`) = hai tab: mỗi tab một `SocketService`,
      // một socket riêng; dùng chung localStorage + cookie như hai tab thật.
      const tab = () => taoSocketGia();
      const sockA = tab();
      const sockB = tab();
      hangSocket.push(sockA.socket, sockB.socket);

      vi.resetModules();
      const tabA = await import("./client");
      vi.resetModules();
      const tabB = await import("./client");
      expect(tabA.socketService).not.toBe(tabB.socketService);

      tabA.socketService.connect();
      tabB.socketService.connect();
      sockA.fire("connect");
      sockB.fire("connect");

      sockA.fire("realtime_suspended", SUSPENDED);
      sockB.fire("realtime_suspended", SUSPENDED);
      sockA.fire("disconnect", "io server disconnect");
      sockB.fire("disconnect", "io server disconnect");
      await choKiemDau();

      expect(apiGet).toHaveBeenCalledTimes(1);

      // R29: tab bị giãn KHÔNG tin kết quả của tab kia — nó tự kiểm sau mốc +
      // khoảng giãn + jitter, tới kết quả của CHÍNH nó (200 ⇒ xong), rồi thôi.
      await vi.advanceTimersByTimeAsync(REALTIME_VERIFY_MIN_INTERVAL_MS + REALTIME_COALESCE_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(10 * 60_000);
      expect(apiGet).toHaveBeenCalledTimes(2);

      tabA.stopSessionVerifyChain();
      tabB.stopSessionVerifyChain();
      tabA.socketService.disconnect();
      tabB.socketService.disconnect();
    });
  });

  describe("R28 — pha thưa có kiểm khi focus / hiện tab", () => {
    /** Đi hết pha nhanh với 503 liên tục: 1 + 5 lần. */
    async function vaoPhaThua() {
      apiGet.mockImplementation(() => Promise.reject(loi(503)));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      for (let lan = 1; lan <= REALTIME_REVERIFY_MAX_ATTEMPTS; lan++) await choKiemLai();
      expect(apiGet).toHaveBeenCalledTimes(1 + REALTIME_REVERIFY_MAX_ATTEMPTS);
    }

    it("focus ở pha thưa (đã quá 30 s từ lần kiểm trước) ⇒ kiểm ngay một lần", async () => {
      await vaoPhaThua();

      window.dispatchEvent(new Event("focus"));
      await vi.advanceTimersByTimeAsync(REALTIME_FOCUS_VERIFY_JITTER_MS);

      expect(apiGet).toHaveBeenCalledTimes(2 + REALTIME_REVERIFY_MAX_ATTEMPTS);
      daDiLoiTam();
    });

    it("visibilitychange (tab hiện lại) ở pha thưa ⇒ kiểm ngay; focus ngay sau đó bị gom", async () => {
      await vaoPhaThua();

      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(REALTIME_FOCUS_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2 + REALTIME_REVERIFY_MAX_ATTEMPTS);

      window.dispatchEvent(new Event("focus"));
      await vi.advanceTimersByTimeAsync(REALTIME_FOCUS_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2 + REALTIME_REVERIFY_MAX_ATTEMPTS);

      // Bị gom KHÔNG huỷ lịch thưa: nhịp thưa kế tiếp vẫn tới.
      await vi.advanceTimersByTimeAsync(REALTIME_SPARSE_VERIFY_MS + REALTIME_SPARSE_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(3 + REALTIME_REVERIFY_MAX_ATTEMPTS);
    });

    it("focus ở pha NHANH ⇒ không kiểm thêm (đã có lịch 60 s)", async () => {
      apiGet.mockImplementation(() => Promise.reject(loi(503)));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      await vi.advanceTimersByTimeAsync(40_000);

      window.dispatchEvent(new Event("focus"));
      await vi.advanceTimersByTimeAsync(REALTIME_FOCUS_VERIFY_JITTER_MS);

      expect(apiGet).toHaveBeenCalledTimes(1);
    });

    it("pha thưa gặp 200 ⇒ xong: gỡ nghe focus, không kiểm thêm", async () => {
      await vaoPhaThua();
      apiGet.mockImplementation(() => Promise.resolve({ data: {} }));

      await vi.advanceTimersByTimeAsync(REALTIME_SPARSE_VERIFY_MS + REALTIME_SPARSE_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2 + REALTIME_REVERIFY_MAX_ATTEMPTS);

      await vi.advanceTimersByTimeAsync(60 * 60_000);
      window.dispatchEvent(new Event("focus"));
      await vi.advanceTimersByTimeAsync(REALTIME_FOCUS_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2 + REALTIME_REVERIFY_MAX_ATTEMPTS);
    });

    /** R30: kiểm khi focus chờ jitter 0..3 s — N tab không cùng bắn một lúc. */
    it("R30: focus KHÔNG gửi ngay — chờ jitter (0..3 s) rồi mới gửi", async () => {
      await vaoPhaThua();
      // `Math.random` = 0.5 ⇒ jitter = 1,5 s.
      const jitterMs = Math.floor(0.5 * REALTIME_FOCUS_VERIFY_JITTER_MS);

      window.dispatchEvent(new Event("focus"));
      await vi.advanceTimersByTimeAsync(jitterMs - 1);
      expect(apiGet).toHaveBeenCalledTimes(1 + REALTIME_REVERIFY_MAX_ATTEMPTS);

      await vi.advanceTimersByTimeAsync(1);
      expect(apiGet).toHaveBeenCalledTimes(2 + REALTIME_REVERIFY_MAX_ATTEMPTS);
    });

    it("R30: hai sự kiện focus liền nhau trong lúc chờ jitter ⇒ chỉ MỘT lượt", async () => {
      await vaoPhaThua();

      window.dispatchEvent(new Event("focus"));
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(REALTIME_FOCUS_VERIFY_JITTER_MS);

      expect(apiGet).toHaveBeenCalledTimes(2 + REALTIME_REVERIFY_MAX_ATTEMPTS);
    });

    /** Gói C R34 (owner 27-11-2026, Codex X3): trần tần suất TRONG TAB, kể cả khi storage bị chặn. */
    function chanStorage() {
      vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
        throw new DOMException("blocked", "SecurityError");
      });
      vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
        throw new DOMException("blocked", "SecurityError");
      });
    }

    it("R34: storage bị chặn — hai lần focus cách 10 s ⇒ chỉ MỘT lần kiểm (≤ 1 / 30 s trong tab)", async () => {
      chanStorage();
      await vaoPhaThua();

      window.dispatchEvent(new Event("focus"));
      await vi.advanceTimersByTimeAsync(REALTIME_FOCUS_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2 + REALTIME_REVERIFY_MAX_ATTEMPTS);

      await vi.advanceTimersByTimeAsync(10_000);
      window.dispatchEvent(new Event("focus"));
      await vi.advanceTimersByTimeAsync(REALTIME_FOCUS_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2 + REALTIME_REVERIFY_MAX_ATTEMPTS);

      // Qua 30 s từ lần gửi trước ⇒ được kiểm lại.
      await vi.advanceTimersByTimeAsync(20_000);
      window.dispatchEvent(new Event("focus"));
      await vi.advanceTimersByTimeAsync(REALTIME_FOCUS_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(3 + REALTIME_REVERIFY_MAX_ATTEMPTS);
    });

    it("R34: storage bị chặn — cắt tạm lần hai trong 30 s ⇒ lượt đầu của chuỗi mới bị GIÃN, rồi vẫn kiểm", async () => {
      chanStorage();
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).toHaveBeenCalledTimes(1);

      vi.advanceTimersByTime(8_000);
      fire("connect");
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).toHaveBeenCalledTimes(1);

      await vi.advanceTimersByTimeAsync(REALTIME_VERIFY_MIN_INTERVAL_MS + REALTIME_COALESCE_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2);
    });
  });

  /**
   * Codex V1, kịch bản 2 (R29). Bản `1233aa5f`: sau một lần kiểm 503, socket hết
   * số lần nối lại sẽ gọi `disconnect()` — xoá lịch kiểm và listener focus khi
   * phiên chưa được xác minh. Nay chuỗi thuộc module riêng; socket không dừng
   * được nó.
   */
  describe("R29 — chuỗi kiểm KHÔNG chết theo socket; chỉ kết quả rõ / đăng xuất dừng nó", () => {
    it("V1-2: 503, rồi socket BỎ CUỘC sau số lần nối lại tối đa ⇒ lượt kiểm lại đã hẹn VẪN tới", async () => {
      apiGet.mockImplementation(() => Promise.reject(loi(503)));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).toHaveBeenCalledTimes(1);

      // Lỗi nối lại KHÁC lý do tạm ⇒ đếm tới `maxReconnectAttempts` (5) ⇒
      // `SocketService` tự `disconnect()`.
      for (let i = 0; i < 5; i++) fire("connect_error", new Error("xhr poll error"));
      expect(fakeSocket.disconnect).toHaveBeenCalled();

      await choKiemLai();
      expect(apiGet).toHaveBeenCalledTimes(2);
      daDiLoiTam();
    });

    it("V1-2: ở pha thưa, socketService.disconnect() ⇒ focus VẪN kích kiểm, lịch thưa VẪN tới", async () => {
      apiGet.mockImplementation(() => Promise.reject(loi(503)));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      for (let lan = 1; lan <= REALTIME_REVERIFY_MAX_ATTEMPTS; lan++) await choKiemLai();
      expect(apiGet).toHaveBeenCalledTimes(1 + REALTIME_REVERIFY_MAX_ATTEMPTS);

      socketService.disconnect();

      window.dispatchEvent(new Event("focus"));
      await vi.advanceTimersByTimeAsync(REALTIME_FOCUS_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2 + REALTIME_REVERIFY_MAX_ATTEMPTS);

      await vi.advanceTimersByTimeAsync(REALTIME_SPARSE_VERIFY_MS + REALTIME_SPARSE_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(3 + REALTIME_REVERIFY_MAX_ATTEMPTS);
    });

    it("đăng xuất (cờ chặn bật — clearClientAuthState) ⇒ chuỗi dừng: không lượt hẹn, focus không kích", async () => {
      apiGet.mockImplementation(() => Promise.reject(loi(503)));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      for (let lan = 1; lan <= REALTIME_REVERIFY_MAX_ATTEMPTS; lan++) await choKiemLai();
      expect(apiGet).toHaveBeenCalledTimes(1 + REALTIME_REVERIFY_MAX_ATTEMPTS);

      setApiLoggedOut(true);
      await vi.advanceTimersByTimeAsync(REALTIME_SPARSE_VERIFY_MS + REALTIME_SPARSE_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(1 + REALTIME_REVERIFY_MAX_ATTEMPTS);

      // Chuỗi đã dừng ở nhịp trên (gỡ cả nghe focus): tắt cờ rồi focus vẫn không kích.
      setApiLoggedOut(false);
      window.dispatchEvent(new Event("focus"));
      await vi.advanceTimersByTimeAsync(REALTIME_FOCUS_VERIFY_JITTER_MS);
      await vi.advanceTimersByTimeAsync(REALTIME_SPARSE_VERIFY_MS + REALTIME_SPARSE_VERIFY_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(1 + REALTIME_REVERIFY_MAX_ATTEMPTS);
    });
  });

  /**
   * Gói C R33 (owner 27-11-2026, Codex X2) — phản hồi của PHIÊN CŨ tới muộn.
   *
   * Đúng kịch bản Codex: lượt kiểm của phiên cũ đang chờ phản hồi; luồng đổi
   * mật khẩu dọn auth (`clearClientAuthState`) rồi đăng nhập mới bật lại request
   * (`markAuthenticatedSession`) — NGAY, không chờ nhịp nào (ca lượt 7 ở khối
   * R29 chờ nhịp dừng rồi mới tắt cờ, nên không phủ ca này). Phản hồi cũ tới
   * SAU đó không được đá phiên mới.
   */
  describe("R33 — phản hồi trễ của phiên CŨ không quyết gì cho phiên MỚI", () => {
    function phanHoiTreo() {
      // Kiểu khớp đúng `apiGet` (`Promise<{ data: {} }>`): CI lượt 8 đỏ type-check
      // vì `resolve` không gán được cho `(value: unknown) => void`.
      let tra!: (value: { data: {} }) => void;
      let loiTre!: (error: unknown) => void;
      apiGet.mockImplementationOnce(
        () =>
          new Promise<{ data: {} }>((resolve, reject) => {
            tra = resolve;
            loiTre = reject;
          }),
      );
      return { tra: (v: { data: {} }) => tra(v), loi: (e: unknown) => loiTre(e) };
    }

    /** Đổi mật khẩu ⇒ dọn auth ⇒ đăng nhập lại, liền một mạch (cùng hàm production). */
    function doiPhienNgay() {
      clearClientAuthState();
      markAuthenticatedSession();
    }

    it("X2: 401 của lượt kiểm phiên cũ tới SAU khi đã đăng nhập lại ⇒ KHÔNG force_login, không hẹn lại", async () => {
      const treo = phanHoiTreo();
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).toHaveBeenCalledTimes(1);

      doiPhienNgay();
      expect(isApiLoggedOut()).toBe(false);
      const logoutTruoc = authStore.logout.mock.calls.length;

      treo.loi(loi(401));
      await vi.advanceTimersByTimeAsync(0);

      expect(locationGia.href).toBe("");
      expect(isApiLoggedOut()).toBe(false);
      expect(authStore.logout.mock.calls.length).toBe(logoutTruoc);

      await vi.advanceTimersByTimeAsync(30 * 60_000);
      expect(apiGet).toHaveBeenCalledTimes(1);
    });

    it("X2: 503 của lượt kiểm phiên cũ tới sau khi đổi phiên ⇒ KHÔNG hẹn kiểm lại cho chuỗi cũ", async () => {
      const treo = phanHoiTreo();
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      doiPhienNgay();
      treo.loi(loi(503));
      await vi.advanceTimersByTimeAsync(0);

      await vi.advanceTimersByTimeAsync(30 * 60_000);
      expect(apiGet).toHaveBeenCalledTimes(1);
      expect(locationGia.href).toBe("");
    });

    it("X2: phiên MỚI bị cắt tạm khi lượt cũ còn treo ⇒ chuỗi MỚI vẫn tự kiểm; phản hồi cũ tới sau bị bỏ qua", async () => {
      const treo = phanHoiTreo();
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      doiPhienNgay();
      vi.advanceTimersByTime(1000);
      // Q-1 (Codex rà phần chênh lần 2): sự kiện của socket mở từ phiên CŨ không
      // còn tác động lên tab. Phiên MỚI có socket MỚI — đúng như SocketHandler
      // (`isAuthenticated` tắt rồi bật ⇒ `disconnect()` rồi `connect()`). Bản
      // trước phát ba sự kiện dưới trên CHÍNH socket cũ.
      socketService.disconnect();
      socketService.connect();
      expect(gia.moiNhat, "phiên mới phải có socket MỚI").not.toBe(fakeSocket);
      fire("connect");
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");

      // Trần trong tab (R34) giãn lượt đầu của chuỗi mới tới ~30 s sau lần gửi cũ.
      await vi.advanceTimersByTimeAsync(REALTIME_VERIFY_MIN_INTERVAL_MS + REALTIME_COALESCE_JITTER_MS);
      expect(apiGet).toHaveBeenCalledTimes(2);

      // Phản hồi của phiên cũ tới muộn: không được làm gì.
      treo.loi(loi(401));
      await vi.advanceTimersByTimeAsync(0);
      expect(locationGia.href).toBe("");
      expect(isApiLoggedOut()).toBe(false);
    });

    /**
     * Gói C R41 (owner 28-11-2026, Codex Z1): tab KHÁC đăng nhập. Thế hệ của
     * tab NÀY không đổi — chỉ kỷ nguyên đăng nhập dùng chung đổi.
     *  (a) sự kiện `storage` CHƯA tới (nó tới bất đồng bộ): chỉ lớp so kỷ
     *      nguyên lúc phản hồi về canh;
     *  (b) sự kiện đã tới: thêm lớp listener (sang thế hệ mới).
     */
    it("Z1 (a): tab khác đăng nhập khi lượt kiểm còn treo, CHƯA có sự kiện storage ⇒ 401 cũ KHÔNG force_login, chuỗi cũ dừng", async () => {
      const treo = phanHoiTreo();
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).toHaveBeenCalledTimes(1);

      writeNewLoginEpoch(77); // tab B đăng nhập: cookie mới, kỷ nguyên mới

      treo.loi(loi(401));
      await vi.advanceTimersByTimeAsync(0);

      expect(locationGia.href).toBe("");
      expect(isApiLoggedOut()).toBe(false);
      await vi.advanceTimersByTimeAsync(30 * 60_000);
      expect(apiGet).toHaveBeenCalledTimes(1);
    });

    it("Z1 (b): như (a) nhưng sự kiện storage ĐÃ tới (listener) ⇒ 401 cũ KHÔNG force_login", async () => {
      const treo = phanHoiTreo();
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      const truoc = window.localStorage.getItem(LOGIN_EPOCH_KEY);
      writeNewLoginEpoch(77);
      handleLoginEpochStorageEvent(
        new StorageEvent("storage", {
          key: LOGIN_EPOCH_KEY,
          oldValue: truoc,
          newValue: window.localStorage.getItem(LOGIN_EPOCH_KEY),
        }),
      );

      treo.loi(loi(401));
      await vi.advanceTimersByTimeAsync(0);

      expect(locationGia.href).toBe("");
      expect(isApiLoggedOut()).toBe(false);
    });
  });

  it.each<[string, unknown, string]>([
    ["401 không cờ", { isAxiosError: true, response: { status: 401 } }, "dead"],
    ["401 có cờ giữ phiên", markSessionKeptAlive({ isAxiosError: true, response: { status: 401 } }), "transient"],
    ["503", { isAxiosError: true, response: { status: 503 } }, "transient"],
    ["500", { isAxiosError: true, response: { status: 500 } }, "transient"],
    ["429", { isAxiosError: true, response: { status: 429 } }, "transient"],
    ["mạng (không response)", { isAxiosError: true, message: "Network Error" }, "transient"],
    ["403", { isAxiosError: true, response: { status: 403 } }, "stop"],
    ["không phải lỗi axios", new Error("lạ"), "stop"],
  ])("phân loại: %s ⇒ %s", (_label, error, expected) => {
    expect(classifySessionVerifyFailure(error)).toBe(expected);
  });

  it("phân loại: tab ĐÃ đăng xuất ⇒ stop, kể cả 401 không cờ", () => {
    setApiLoggedOut(true);
    expect(
      classifySessionVerifyFailure({ isAxiosError: true, response: { status: 401 } }),
    ).toBe("stop");
  });
});

it("hằng câu 6.2 đúng NGUYÊN VĂN bản owner duyệt", () => {
  expect(REALTIME_SUSPENDED_MESSAGE).toBe(
    "Tạm mất cập nhật trực tiếp — trang vẫn dùng được; tải lại trang để xem số mới.",
  );
});
