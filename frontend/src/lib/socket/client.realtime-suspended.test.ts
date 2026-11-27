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

const handlers = vi.hoisted(() => ({} as Record<string, (...args: unknown[]) => void>));
const fakeSocket = vi.hoisted(() => ({
  connected: false,
  on: vi.fn(),
  emit: vi.fn(),
  disconnect: vi.fn(),
  connect: vi.fn(),
  io: { opts: {} as Record<string, unknown> },
}));

// R22: ca "hai tab" cần mỗi tab một socket riêng — xếp sẵn vào hàng đợi, `io()`
// lấy lần lượt; hàng rỗng thì trả socket mặc định như mọi ca khác.
const hangSocket = vi.hoisted(() => [] as unknown[]);
vi.mock("socket.io-client", () => ({ io: vi.fn(() => hangSocket.shift() ?? fakeSocket) }));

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
vi.mock("@/lib/api/client", () => ({ api: { get: apiGet } }));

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
  classifySessionVerifyFailure,
} from "./client";
import {
  isApiLoggedOut,
  setApiLoggedOut,
  writeSessionVerifyAt,
} from "@/lib/api/session-flags";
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
  fakeSocket.on.mockImplementation((event: string, h: (...args: unknown[]) => void) => {
    handlers[event] = h;
  });
  locationGia.href = "";
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: locationGia,
  });
  socketService.connect();
  fire("connect");
});

afterEach(() => {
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
    expect(apiGet).toHaveBeenCalledWith("/api/users/me");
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
    it("503 liên tục ⇒ đúng 1 + 5 lần rồi THÔI", async () => {
      apiGet.mockImplementation(() => Promise.reject(loi(503)));
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();
      expect(apiGet).toHaveBeenCalledTimes(1);

      for (let lan = 1; lan <= REALTIME_REVERIFY_MAX_ATTEMPTS; lan++) {
        await choKiemLai();
        expect(apiGet).toHaveBeenCalledTimes(1 + lan);
      }

      await vi.advanceTimersByTimeAsync(10 * 60_000);
      expect(apiGet).toHaveBeenCalledTimes(1 + REALTIME_REVERIFY_MAX_ATTEMPTS);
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
    it("Redis chập chờn: cắt tạm lần hai trong 30 s ⇒ KHÔNG gọi thêm", async () => {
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

    it("tab KHÁC vừa kiểm (mốc trong localStorage) ⇒ tab này gom, không gửi", async () => {
      writeSessionVerifyAt(Date.now() - 5000);
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      expect(apiGet).not.toHaveBeenCalled();
    });

    it("mốc ở TƯƠNG LAI (lệch đồng hồ) ⇒ không tin, vẫn kiểm", async () => {
      writeSessionVerifyAt(Date.now() + 60 * 60_000);
      fire("realtime_suspended", SUSPENDED);
      fire("disconnect", "io server disconnect");
      await choKiemDau();

      expect(apiGet).toHaveBeenCalledTimes(1);
    });

    it("HAI tab độc lập cùng nhận một lần cắt tạm ⇒ chỉ MỘT lần kiểm", async () => {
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

      tabA.socketService.disconnect();
      tabB.socketService.disconnect();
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
