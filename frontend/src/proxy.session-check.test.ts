/**
 * Việc 1, lượt 1 (C5 bước 3.3) — lớp đầu web HỎI máy chủ trước khi quyết ở `/login`, và KHÔNG BAO GIỜ ghi cookie.
 *
 * Gốc lỗi (socket 401 sau đăng nhập): phản hồi `/login?force_login=true` của proxy ra lệnh xoá cả ba cookie; phản hồi ấy về muộn thì
 * xoá luôn cookie của lần đăng nhập MỚI vừa xong ở tab khác. Nay proxy không ghi cookie nào. Ở `/login` có access token dùng được,
 * nó hỏi `GET /api/users/me` (chỉ mang `access_token`) với hạn 3.000 ms và quyết theo ba kết luận:
 *  - máy chủ trả 200 kèm `id` số ⇒ phiên SỐNG ⇒ 307 tới đích Đ1 (`force_login` ⇒ `/profile`; `/login` trần ⇒ trang chủ của vai
 *    đọc từ chính token máy chủ vừa nhận);
 *  - 401 / 400 / 403 ⇒ hiện ô đăng nhập;
 *  - mọi thứ khác (hết hạn, 5xx, 429, lỗi mạng, thiếu địa chỉ máy chủ, thân hỏng, đồng hồ hỏng) ⇒ "chưa xác nhận": trang nhận
 *    request header `x-qlts-session-check: unconfirmed` + `Cache-Control: private, no-store`.
 *
 * Chạy proxy THẬT với `NextRequest` (khuôn `proxy.test.ts`). `fetch` thay bằng `vi.stubGlobal` — tệp này KHÔNG nhập máy chủ giả MSW.
 * Môi trường: project `jsdom` của `vitest.config.ts` (mọi `*.test.ts` không đuôi `.node`).
 *
 * Kỳ vọng VIẾT TAY (tên header, URL máy chủ, đích) — không nhập hằng từ mã đang kiểm, để đổi hằng phía mã thì ca đỏ.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";

import { proxy } from "./proxy";

const BASE = "https://qlts.tnpc.edu.vn";
const BACKEND = "http://backend:8000";
const ME_URL = "http://backend:8000/api/users/me";
/** Header nội bộ proxy gắn cho trang đăng nhập. */
const CHECK_HEADER = "x-qlts-session-check";
/** Dạng Next chuyển tiếp một REQUEST header xuống Server Component (`NextResponse.next({ request: { headers } })`). */
const FORWARDED_CHECK = `x-middleware-request-${CHECK_HEADER}`;

const fetchMock = vi.fn();

beforeEach(() => {
  vi.stubEnv("BACKEND_INTERNAL_URL", BACKEND);
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

/** JWT không ký (proxy chỉ giải mã payload, không kiểm chữ ký). */
function makeToken(payload: Record<string, unknown>): string {
  const b64 = (obj: unknown) =>
    Buffer.from(JSON.stringify(obj))
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64(payload)}.sig`;
}

interface TokenOptions {
  role?: unknown;
  expiresInSeconds?: number;
}

/** Access token DÙNG ĐƯỢC (đúng loại, còn hạn, có `jti`) — trừ khi ca chủ ý cho hết hạn. */
function accessToken({ role = "officer", expiresInSeconds = 600 }: TokenOptions = {}): string {
  return makeToken({
    sub: "nguoi-dung-thu",
    user_id: 9,
    role,
    type: "access",
    jti: "jti-kiem-phien",
    exp: Math.floor(Date.now() / 1000) + expiresInSeconds,
  });
}

interface RequestOptions {
  /** `undefined` ⇒ token mặc định; `null` ⇒ không có cookie `access_token`. */
  token?: string | null;
  headers?: Record<string, string>;
}

/** Request tới `path` mang đủ cookie phía trình duyệt: `access_token` (trừ khi `token: null`), `csrf_token`, `refresh_token`. */
function requestTo(path: string, { token, headers }: RequestOptions = {}): NextRequest {
  const req = new NextRequest(new URL(path, BASE), { headers });
  const value = token === undefined ? accessToken() : token;
  if (value !== null) req.cookies.set("access_token", value);
  req.cookies.set("csrf_token", "gen-1");
  req.cookies.set("refresh_token", "refresh-song-30-ngay");
  return req;
}

interface FakeBackendResponse {
  status: number;
  ok: boolean;
  headers: Headers;
  json: ReturnType<typeof vi.fn>;
}

/** Phản hồi giả của `GET /api/users/me`. `json` là spy để ca biết thân có bị đọc hay không. */
function backendResponse(
  status: number,
  body: unknown = { id: 9 },
  headers?: HeadersInit,
): FakeBackendResponse {
  return {
    status,
    ok: status >= 200 && status < 300,
    headers: new Headers(headers),
    json: vi.fn(async () => body),
  };
}

/** Máy chủ trả lời NGAY (vi nhiệm) với mã trạng thái cho trước. */
function answer(status: number, body?: unknown, headers?: HeadersInit) {
  fetchMock.mockImplementation(async () => backendResponse(status, body, headers));
}

/**
 * Tên cookie mà phản hồi GHI (đặt hay xoá) — mẫu `deletedCookieNames` của `proxy.test.ts` nhưng đếm MỌI dòng ghi: proxy không
 * được đặt cookie nào, không chỉ không được xoá.
 */
function cookieWrites(res: Response): string[] {
  const headers = res.headers as Headers & { getSetCookie?: () => string[] };
  const raw =
    typeof headers.getSetCookie === "function"
      ? headers.getSetCookie()
      : (headers.get("set-cookie") ?? "").split(/,(?=[^;]+?=)/);
  return raw
    .map((c) => c.trim())
    .filter((c) => c !== "")
    .map((c) => c.split("=")[0].trim())
    .sort();
}

/** Đích chuyển hướng (đường + query); không chuyển hướng ⇒ `null`. */
function destination(res: Response): string | null {
  const loc = res.headers.get("location");
  if (loc === null) return null;
  const url = new URL(loc, BASE);
  return url.pathname + url.search;
}

/** Trang đăng nhập hiện Ô đăng nhập: cho đi tiếp, không chuyển hướng, không mang dấu "chưa xác nhận". */
function expectLoginForm(res: Response) {
  expect(res.status).toBe(200);
  expect(res.headers.get("location")).toBeNull();
  expect(res.headers.get(FORWARDED_CHECK)).toBeNull();
}

/** Trang đăng nhập hiện "Chưa xác nhận được phiên đăng nhập". */
function expectUnconfirmed(res: Response) {
  expect(res.status).toBe(200);
  expect(res.headers.get("location")).toBeNull();
  expect(res.headers.get(FORWARDED_CHECK)).toBe("unconfirmed");
  expect(res.headers.get("cache-control")).toBe("private, no-store");
}

// ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

describe("U1 — proxy KHÔNG ghi cookie nào, ở MỌI nhánh (I1)", () => {
  it("U1-a: /login trần, máy chủ xác nhận phiên sống ⇒ không ghi cookie", async () => {
    answer(200);
    expect(cookieWrites(await proxy(requestTo("/login")))).toEqual([]);
  });

  it("U1-b: /login trần, máy chủ trả 401 (hiện ô) ⇒ không ghi cookie", async () => {
    answer(401);
    expect(cookieWrites(await proxy(requestTo("/login")))).toEqual([]);
  });

  it("U1-c: /login trần, máy chủ trả 500 (chưa xác nhận) ⇒ không ghi cookie", async () => {
    answer(500);
    expect(cookieWrites(await proxy(requestTo("/login")))).toEqual([]);
  });

  it("U1-d: /login?force_login=true, phiên sống ⇒ không ghi cookie", async () => {
    answer(200);
    expect(cookieWrites(await proxy(requestTo("/login?force_login=true")))).toEqual([]);
  });

  it("U1-e: /login?force_login=true, máy chủ trả 401 (hiện ô) ⇒ không ghi cookie", async () => {
    answer(401);
    expect(cookieWrites(await proxy(requestTo("/login?force_login=true")))).toEqual([]);
  });

  it("U1-f: /login?force_login=true, máy chủ trả 500 (chưa xác nhận) ⇒ không ghi cookie", async () => {
    answer(500);
    expect(cookieWrites(await proxy(requestTo("/login?force_login=true")))).toEqual([]);
  });

  it("U1-g: /login?reauth=true ⇒ không ghi cookie (kể cả access_token)", async () => {
    answer(200);
    expect(cookieWrites(await proxy(requestTo("/login?reauth=true")))).toEqual([]);
  });

  it("U1-h: /login?reauth=true&force_login=true ⇒ không ghi cookie", async () => {
    answer(200);
    expect(cookieWrites(await proxy(requestTo("/login?reauth=true&force_login=true")))).toEqual([]);
  });

  it("U1-i: /register?force_login=true ⇒ không ghi cookie", async () => {
    answer(200);
    expect(cookieWrites(await proxy(requestTo("/register?force_login=true")))).toEqual([]);
  });

  it("U1-j: route được bảo vệ + token hỏng ⇒ về /login nhưng không ghi cookie", async () => {
    answer(200);
    expect(cookieWrites(await proxy(requestTo("/admissions/611", { token: "khong-phai-jwt" })))).toEqual([]);
  });

  it("U1-k: route được bảo vệ + token hết hạn QUÁ cửa sổ refresh ⇒ về /login nhưng không ghi cookie", async () => {
    answer(200);
    const req = requestTo("/admissions/611", { token: accessToken({ expiresInSeconds: -31 * 24 * 3600 }) });
    expect(cookieWrites(await proxy(req))).toEqual([]);
  });

  it("U1-l: prefetch /login ⇒ không ghi cookie", async () => {
    answer(200);
    const req = requestTo("/login", { headers: { "next-router-prefetch": "1" } });
    expect(cookieWrites(await proxy(req))).toEqual([]);
  });

  it("U1-m: /login với access token đã hết hạn ⇒ không ghi cookie", async () => {
    answer(200);
    const req = requestTo("/login", { token: accessToken({ expiresInSeconds: -120 }) });
    expect(cookieWrites(await proxy(req))).toEqual([]);
  });

  it("U1-n: /login không có access cookie ⇒ không ghi cookie", async () => {
    answer(200);
    expect(cookieWrites(await proxy(requestTo("/login", { token: null })))).toEqual([]);
  });
});

describe("U2 — phiên SỐNG ở /login ⇒ đích theo Đ1 (I2b)", () => {
  it("U2-a: /login?force_login=true&redirect=… phiên sống ⇒ 307 /profile, BỎ redirect", async () => {
    answer(200);
    const res = await proxy(requestTo("/login?force_login=true&redirect=%2Fadmissions%2F611"));
    expect(res.status).toBe(307);
    expect(destination(res)).toBe("/profile");
  });

  it("U2-b: /login trần, token vai officer, phiên sống ⇒ 307 /dashboard/officer", async () => {
    answer(200);
    const res = await proxy(requestTo("/login"));
    expect(res.status).toBe(307);
    expect(destination(res)).toBe("/dashboard/officer");
  });

  it.each([
    ["vai lạ \"vai_tu_tao\"", "vai_tu_tao"],
    ["số 5", 5],
    ['mảng ["admin"]', ["admin"]],
  ])("U2-c: /login trần, claim vai %s, phiên sống ⇒ 307 /profile", async (_ten, vai) => {
    answer(200);
    const res = await proxy(requestTo("/login", { token: accessToken({ role: vai }) }));
    expect(res.status).toBe(307);
    expect(destination(res)).toBe("/profile");
  });

  it("U2-d: vai đọc từ TOKEN máy chủ vừa nhận, không từ thân phản hồi (token accountant, thân nói officer ⇒ /finance)", async () => {
    answer(200, { id: 9, role: "officer" });
    const res = await proxy(requestTo("/login", { token: accessToken({ role: "accountant" }) }));
    expect(res.status).toBe(307);
    expect(destination(res)).toBe("/finance");
  });

  it("U2-e: /login trần, token dùng được nhưng máy chủ trả 401 ⇒ hiện ô (hỏi đúng MỘT lần, không tự chuyển theo JWT)", async () => {
    answer(401);
    const res = await proxy(requestTo("/login"));
    expectLoginForm(res);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

const TU_CHOI: Array<[string, number]> = [
  ["U4-a", 401],
  ["U4-b", 400],
  ["U4-c", 403],
];

describe("U4 — máy chủ từ chối phiên ⇒ hiện ô đăng nhập (I2b)", () => {
  it.each(TU_CHOI)("%s: máy chủ trả %i ⇒ 200, không Location, không dấu \"chưa xác nhận\"", async (_ma, status) => {
    answer(status);
    expectLoginForm(await proxy(requestTo("/login")));
  });
});

describe("U5 — không xác nhận được ⇒ \"chưa xác nhận\" (I2b)", () => {
  it("U5-a: fetch ném AbortError ngay ⇒ chưa xác nhận", async () => {
    fetchMock.mockImplementation(async () => {
      throw new DOMException("The operation was aborted.", "AbortError");
    });
    expectUnconfirmed(await proxy(requestTo("/login")));
  });

  it("U5-b: máy chủ trả 500 ⇒ chưa xác nhận", async () => {
    answer(500);
    expectUnconfirmed(await proxy(requestTo("/login")));
  });

  it("U5-c: máy chủ trả 429 ⇒ chưa xác nhận", async () => {
    answer(429);
    expectUnconfirmed(await proxy(requestTo("/login")));
  });

  it("U5-d: lỗi mạng (TypeError) ⇒ chưa xác nhận", async () => {
    fetchMock.mockImplementation(async () => {
      throw new TypeError("fetch failed");
    });
    expectUnconfirmed(await proxy(requestTo("/login")));
  });

  it("U5-e: thiếu BACKEND_INTERNAL_URL ⇒ chưa xác nhận, KHÔNG hỏi đi đâu khác", async () => {
    vi.stubEnv("BACKEND_INTERNAL_URL", undefined);
    answer(200);
    expectUnconfirmed(await proxy(requestTo("/login")));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("U5-f: máy chủ trả 200 mà thân không có id SỐ ⇒ chưa xác nhận", async () => {
    answer(200, { id: "9", username: "nguoi-dung-thu" });
    expectUnconfirmed(await proxy(requestTo("/login")));
  });
});

describe("U6 — hình dạng request hỏi máy chủ (I2)", () => {
  it("U6: đúng URL, đúng MỘT lần, cookie CHỈ access_token, X-Real-IP lấy từ x-real-ip vào", async () => {
    answer(200);
    const token = accessToken();
    const req = requestTo("/login", {
      token,
      headers: { "x-real-ip": "203.0.113.7", "x-forwarded-for": "198.51.100.23" },
    });
    await proxy(req);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [unknown, RequestInit];
    expect(String(url)).toBe(ME_URL);
    expect(init.method ?? "GET").toBe("GET");
    expect(init.cache).toBe("no-store");
    expect(init.redirect).toBe("manual");
    expect(init.signal).toBeInstanceOf(AbortSignal);
    const sent = new Headers(init.headers);
    expect(sent.get("cookie")).toBe(`access_token=${token}`);
    expect(sent.get("x-real-ip")).toBe("203.0.113.7");
    expect([...sent.keys()].sort()).toEqual(["cookie", "x-real-ip"]);
  });

  it("U6-b: request vào KHÔNG có x-real-ip (chỉ x-forwarded-for) ⇒ không gửi X-Real-IP", async () => {
    answer(200);
    await proxy(requestTo("/login", { headers: { "x-forwarded-for": "198.51.100.23" } }));

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [, init] = fetchMock.mock.calls[0] as [unknown, RequestInit];
    expect(new Headers(init.headers).get("x-real-ip")).toBeNull();
  });
});

describe("U7, U8, U14 — những lối KHÔNG được hỏi máy chủ", () => {
  it("U7: prefetch /login ⇒ không hỏi máy chủ, 204 không lưu đệm", async () => {
    answer(200);
    const res = await proxy(requestTo("/login", { headers: { "next-router-prefetch": "1" } }));
    expect(res.status).toBe(204);
    expect(res.headers.get("cache-control")).toBe("private, no-store");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("U8: /login?reauth=true ⇒ không hỏi máy chủ, hiện ô", async () => {
    answer(200);
    const res = await proxy(requestTo("/login?reauth=true"));
    expectLoginForm(res);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("U14: access token đã hết hạn ở /login ⇒ không hỏi, không sang /session-refresh, hiện ô", async () => {
    answer(200);
    const res = await proxy(requestTo("/login", { token: accessToken({ expiresInSeconds: -120 }) }));
    expect(fetchMock).not.toHaveBeenCalled();
    expect(destination(res)).toBeNull();
    expectLoginForm(res);
  });
});

describe("U9, U13 — không chép gì từ máy chủ, không tin header client gửi (I5)", () => {
  it("U9: máy chủ trả 200 kèm cookie mới ⇒ phản hồi proxy KHÔNG mang cookie nào", async () => {
    answer(200, { id: 9 }, { "set-cookie": "csrf_token=gen-moi; Path=/" });
    const res = await proxy(requestTo("/login"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(cookieWrites(res)).toEqual([]);
  });

  it("U13: client tự gửi x-qlts-session-check: unconfirmed, máy chủ 401 ⇒ request chuyển xuống KHÔNG mang header ấy", async () => {
    answer(401);
    const res = await proxy(requestTo("/login", { headers: { [CHECK_HEADER]: "unconfirmed" } }));
    expect(res.status).toBe(200);
    // Next chỉ giữ những request header có tên trong danh sách ghi đè: danh sách phải CÓ (proxy tự dựng lại header) và
    // KHÔNG chứa header kiểm phiên — nếu proxy cho đi tiếp mà không dựng lại, header của client sẽ đi thẳng xuống trang.
    const overridden = (res.headers.get("x-middleware-override-headers") ?? "").split(",").filter(Boolean);
    expect(overridden.length).toBeGreaterThan(0);
    expect(overridden).not.toContain(CHECK_HEADER);
    expect(res.headers.get(FORWARDED_CHECK)).toBeNull();
  });
});

// ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

describe("U12 — hạn 3.000 ms đo bằng đồng hồ ĐƠN ĐIỆU, mỗi request hỏi đúng một lần (I2b)", () => {
  // Hẹn giờ giả CHỈ `setTimeout`/`clearTimeout` (liệt kê tường minh để `performance` không bị giả theo); `performance.now` do
  // biến `clock` của ca điều khiển ⇒ đồng hồ chạy tới mà hẹn giờ không chạy, trừ khi ca gọi `advanceTimers*`.
  let clock = 0;

  beforeEach(() => {
    clock = 0;
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    vi.spyOn(performance, "now").mockImplementation(() => clock);
  });

  /** Theo dõi proxy đã trả hay chưa mà không `await` nó (proxy treo thì `await` cũng treo). */
  function track(promise: Promise<Response>): { res: Response | null } {
    const state: { res: Response | null } = { res: null };
    void promise.then((res) => {
      state.res = res;
    });
    return state;
  }

  async function flushMicrotasks() {
    for (let i = 0; i < 50; i++) await Promise.resolve();
  }

  /** `fetch` giả trả lời ở mốc `atMs` của hẹn giờ giả, BỎ QUA `signal` (kết nối treo không nghe lệnh huỷ). */
  function answerAt(atMs: number, response: FakeBackendResponse) {
    fetchMock.mockImplementation(
      () =>
        new Promise((resolve) => {
          setTimeout(() => {
            clock = atMs;
            resolve(response);
          }, atMs);
        }),
    );
  }

  /** `fetch` giả: đặt đồng hồ về `at` rồi trả lời NGAY (vi nhiệm). */
  function answerWithClockAt(at: number, response: FakeBackendResponse) {
    fetchMock.mockImplementation(async () => {
      clock = at;
      return response;
    });
  }

  it("U12-a[force_login]: máy chủ trả ở 2.999 ms ⇒ sống ⇒ 307 /profile", async () => {
    answerWithClockAt(2999, backendResponse(200));
    const res = await proxy(requestTo("/login?force_login=true"));
    expect(res.status).toBe(307);
    expect(destination(res)).toBe("/profile");
  });

  it("U12-a[trần]: máy chủ trả ở 2.999 ms ⇒ sống ⇒ 307 /dashboard/officer, và ĐÃ hỏi máy chủ", async () => {
    answerWithClockAt(2999, backendResponse(200));
    const res = await proxy(requestTo("/login"));
    expect(res.status).toBe(307);
    expect(destination(res)).toBe("/dashboard/officer");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("U12-b: máy chủ chưa trả ở 3.001 ms ⇒ proxy ĐÃ trả \"chưa xác nhận\"", async () => {
    answerAt(3500, backendResponse(200));
    const state = track(proxy(requestTo("/login")));
    clock = 3001;
    await vi.advanceTimersByTimeAsync(3001);
    await flushMicrotasks();

    expect(state.res, "ở 3.001 ms proxy phải đã trả").not.toBeNull();
    expectUnconfirmed(state.res!);
  });

  it("U12-c: hết hạn ở /login?force_login=true ⇒ không ghi cookie nào", async () => {
    answerAt(3500, backendResponse(200));
    const state = track(proxy(requestTo("/login?force_login=true")));
    clock = 3001;
    await vi.advanceTimersByTimeAsync(3001);
    await flushMicrotasks();

    expect(state.res, "ở 3.001 ms proxy phải đã trả").not.toBeNull();
    expect(cookieWrites(state.res!)).toEqual([]);
  });

  it("U12-d: phản hồi về MUỘN (3.500 ms) không đổi kết quả đã trả, thân của nó không được đọc", async () => {
    const late = backendResponse(200);
    answerAt(3500, late);
    const state = track(proxy(requestTo("/login")));
    clock = 3001;
    await vi.advanceTimersByTimeAsync(3001);
    await flushMicrotasks();
    const first = state.res;
    expect(first, "ở 3.001 ms proxy phải đã trả").not.toBeNull();

    await vi.advanceTimersByTimeAsync(499);
    await flushMicrotasks();

    expect(state.res).toBe(first);
    expectUnconfirmed(first!);
    expect(late.json).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("U12-e(i): hết hạn ⇒ request ấy KHÔNG tự hỏi lại (fetch đúng 1 lần)", async () => {
    answerAt(3500, backendResponse(200));
    const state = track(proxy(requestTo("/login")));
    clock = 3001;
    await vi.advanceTimersByTimeAsync(3001);
    await flushMicrotasks();
    expect(state.res).not.toBeNull();
    expectUnconfirmed(state.res!);

    // Chạy tiếp thật xa để mọi lần hỏi lại (nếu có) kịp lộ ra.
    await vi.advanceTimersByTimeAsync(10_000);
    await flushMicrotasks();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("U12-e(ii): hai request liên tiếp (hai lần bấm \"Thử lại\") ⇒ tổng đúng 2 lần hỏi", async () => {
    fetchMock.mockImplementation(() => new Promise(() => {}));
    for (let lan = 0; lan < 2; lan++) {
      const state = track(proxy(requestTo("/login")));
      clock += 3001;
      await vi.advanceTimersByTimeAsync(3001);
      await flushMicrotasks();
      expect(state.res, `lần ${lan + 1}: proxy phải đã trả`).not.toBeNull();
      expectUnconfirmed(state.res!);
    }
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("U12-f: đồng hồ đã qua 3.001 ms khi máy chủ trả 200 (hẹn giờ chưa kịp chạy) ⇒ chưa xác nhận", async () => {
    answerWithClockAt(3001, backendResponse(200));
    const res = await proxy(requestTo("/login"));
    expectUnconfirmed(res);
  });

  it("U12-g: máy chủ trả 200 ở 2.000 ms nhưng đọc thân xong đã 3.001 ms ⇒ chưa xác nhận (kiểm lần 2)", async () => {
    fetchMock.mockImplementation(async () => {
      clock = 2000;
      return {
        ...backendResponse(200),
        json: vi.fn(async () => {
          clock = 3001;
          return { id: 9 };
        }),
      };
    });
    const res = await proxy(requestTo("/login"));
    expectUnconfirmed(res);
  });

  it("U12-h: máy chủ trả 401 khi đồng hồ đã 3.001 ms ⇒ chưa xác nhận, KHÔNG phải ô đăng nhập", async () => {
    answerWithClockAt(3001, backendResponse(401));
    const res = await proxy(requestTo("/login"));
    expectUnconfirmed(res);
  });

  it("U12-i1: runtime không có performance.now ⇒ chưa xác nhận, không hỏi máy chủ", async () => {
    vi.stubGlobal("performance", {});
    answer(200);
    const res = await proxy(requestTo("/login"));
    expectUnconfirmed(res);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each([
    ["NaN", Number.NaN],
    ["undefined", undefined],
    ["Infinity", Number.POSITIVE_INFINITY],
  ])("U12-i2: performance.now() trả %s ⇒ chưa xác nhận, không hỏi máy chủ", async (_ten, value) => {
    vi.spyOn(performance, "now").mockReturnValue(value as unknown as number);
    answer(200);
    const res = await proxy(requestTo("/login"));
    expectUnconfirmed(res);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("U12-j: đồng hồ hỏng GIỮA CHỪNG (NaN khi máy chủ trả 200) ⇒ chưa xác nhận", async () => {
    answerWithClockAt(Number.NaN, backendResponse(200));
    const res = await proxy(requestTo("/login"));
    expectUnconfirmed(res);
  });

  it("U12-k: máy chủ trả ĐÚNG mốc 3.000 ms ⇒ đã hết hạn ⇒ chưa xác nhận", async () => {
    answerWithClockAt(3000, backendResponse(200));
    const res = await proxy(requestTo("/login"));
    expectUnconfirmed(res);
  });
});

describe("LO9-e — trang làm mới qua lớp đầu web (Đ2, việc 1 lượt 2)", () => {
  it("LO9-e: /session-refresh?redirect=/admissions&csrf=1, access token dùng được, không `at` ⇒ trang làm mới render (không Location)", async () => {
    answer(200, { id: 7 });
    const res = await proxy(requestTo("/session-refresh?redirect=%2Fadmissions&csrf=1"));
    expect(res.headers.get("location")).toBeNull();
    expect(res.headers.get("cache-control")).toBe("private, no-store");
  });
});
